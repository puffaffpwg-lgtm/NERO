"""Independent numeric TTS ledger; never retain text, audio or remote IDs."""
from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal
import uuid
import json

from nero_backend.usage import now, number, precision

active = ContextVar("voice_usage", default=None)


@contextmanager
def scope(ledger, provider_id, source="desktop", task="speech"):
    token = active.set((ledger, provider_id, source, task))
    try:
        yield
    finally:
        active.reset(token)


@contextmanager
def attempt(protocol, text, model):
    # Enter immediately before the synth POST, after validation/key/DNS preflight.
    state = {"billed_characters": None, "completed": False}
    context = active.get()
    try:
        yield state
    finally:
        if context:
            ledger, provider, source, task = context
            ledger.record(provider, model, source, task, protocol, len(text), state)


def header(state, response, enabled=True):
    if enabled:
        try:
            state["billed_characters"] = str(number(response.headers.get("character-cost")))
        except (ValueError, TypeError):
            pass


class VoiceUsage:
    def __init__(self, registry):
        self.registry = registry

    def initialize(self):
        with self.registry.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS voice_usage_accounts(provider_id TEXT PRIMARY KEY,
                    unit TEXT NOT NULL,balance TEXT NOT NULL,checkpoint INTEGER NOT NULL,updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS voice_usage_coefficients(provider_id TEXT NOT NULL,model_id TEXT NOT NULL,
                    unit TEXT NOT NULL,basis TEXT NOT NULL,coefficient TEXT NOT NULL,PRIMARY KEY(provider_id,model_id));
                CREATE TABLE IF NOT EXISTS voice_usage_events(seq INTEGER PRIMARY KEY AUTOINCREMENT,event_id TEXT UNIQUE NOT NULL,
                    provider_id TEXT,model_id TEXT NOT NULL,source TEXT NOT NULL,task TEXT NOT NULL,protocol TEXT NOT NULL,
                    created_at TEXT NOT NULL,status TEXT NOT NULL,characters_sent INTEGER NOT NULL,billed_characters TEXT,
                    accuracy TEXT NOT NULL,cost TEXT,unit TEXT,basis TEXT,coefficient TEXT);
                CREATE INDEX IF NOT EXISTS voice_usage_provider ON voice_usage_events(provider_id,seq);
                CREATE TABLE IF NOT EXISTS voice_usage_adjustments(id INTEGER PRIMARY KEY AUTOINCREMENT,
                    provider_id TEXT NOT NULL,unit TEXT NOT NULL,amount TEXT NOT NULL,previous_balance TEXT,
                    checkpoint INTEGER NOT NULL,created_at TEXT NOT NULL);
            """)

    @precision()
    def record(self, provider, model, source, task, protocol, characters, state):
        from nero_backend.ai_adapters import looks_like_secret
        if looks_like_secret(model) or any(ord(c) < 32 for c in model):
            model = ""
        billed = state["billed_characters"]
        accuracy = "exact" if billed is not None else "estimated" if state["completed"] else "unknown"
        with self.registry.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            c = db.execute("SELECT * FROM voice_usage_coefficients WHERE provider_id=? AND model_id=?", (provider, model)).fetchone()
            quantity = billed if c and c["basis"] == "billed_character" else str(characters) if state["completed"] else None
            cost = str(Decimal(quantity) * Decimal(c["coefficient"])) if c and quantity is not None else None
            if cost is not None and c["basis"] == "sent_character":
                accuracy = "estimated"
            db.execute("""INSERT INTO voice_usage_events(event_id,provider_id,model_id,source,task,protocol,created_at,status,
                characters_sent,billed_characters,accuracy,cost,unit,basis,coefficient) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (uuid.uuid4().hex, provider, model, source, task, protocol, now(),
                 "completed" if state["completed"] else "incomplete_or_error", characters, billed, accuracy, cost,
                 c["unit"] if c else None, c["basis"] if c else None, c["coefficient"] if c else None))

    @staticmethod
    @precision()
    def remainder(db, account):
        balance, unknown, estimated = Decimal(account["balance"]), 0, False
        for e in db.execute("SELECT cost,unit,accuracy FROM voice_usage_events WHERE provider_id=? AND seq>?",
                            (account["provider_id"], account["checkpoint"])):
            if e["cost"] is None or e["unit"] != account["unit"]:
                unknown += 1
            else:
                balance -= Decimal(e["cost"])
                estimated |= e["accuracy"] != "exact"
        return {"calculated_balance": str(balance), "accuracy": "unknown" if unknown else "estimated" if estimated else "exact", "unpriced_requests": unknown}

    def configure(self, action):
        self.registry.get(action.provider_id)
        with self.registry.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if action.op == "coefficient":
                known = db.execute("SELECT 1 FROM ai_task_routes WHERE provider_id=? AND model_id=? UNION SELECT 1 FROM ai_model_checks WHERE provider_id=? AND model_id=?",
                    (action.provider_id, action.model_id, action.provider_id, action.model_id)).fetchone()
                provider = db.execute("SELECT config FROM ai_providers WHERE id=?", (action.provider_id,)).fetchone()
                catalog = db.execute("SELECT models FROM ai_model_catalogs WHERE provider_id=?", (action.provider_id,)).fetchone()
                if not known and action.model_id != json.loads(provider[0]).get("model_id") and (
                        not catalog or action.model_id not in json.loads(catalog[0])):
                    raise ValueError("model_not_registered")
                db.execute("INSERT OR REPLACE INTO voice_usage_coefficients VALUES(?,?,?,?,?)",
                    (action.provider_id, action.model_id, action.unit, action.basis, action.value))
                return
            if action.op != "balance":
                raise ValueError("invalid_request")
            old = db.execute("SELECT * FROM voice_usage_accounts WHERE provider_id=?", (action.provider_id,)).fetchone()
            checkpoint = db.execute("SELECT COALESCE(MAX(seq),0) FROM voice_usage_events").fetchone()[0]
            db.execute("INSERT INTO voice_usage_adjustments(provider_id,unit,amount,previous_balance,checkpoint,created_at) VALUES(?,?,?,?,?,?)",
                (action.provider_id, action.unit, action.value, self.remainder(db, old)["calculated_balance"] if old else None, checkpoint, now()))
            db.execute("INSERT OR REPLACE INTO voice_usage_accounts VALUES(?,?,?,?,?)", (action.provider_id, action.unit, action.value, checkpoint, now()))

    @precision()
    def snapshot(self, since, until):
        with self.registry.connect() as db:
            db.execute("BEGIN")
            groups = {}
            for e in db.execute("SELECT * FROM voice_usage_events WHERE created_at>=? AND created_at<?", (since, until)):
                keys = ("provider_id", "model_id", "source", "task", "protocol", "accuracy", "unit")
                key = tuple(e[k] for k in keys)
                g = groups.setdefault(key, {**{k: e[k] for k in keys}, "requests": 0, "characters_sent": 0,
                    "billed_characters": None, "cost": None, "priced_requests": 0, "statuses": []})
                g["requests"] += 1
                g["characters_sent"] += e["characters_sent"]
                for field in ("billed_characters", "cost"):
                    if e[field] is not None:
                        g[field] = str(Decimal(g[field] or "0") + Decimal(e[field]))
                g["priced_requests"] += e["cost"] is not None
                if e["status"] not in g["statuses"]:
                    g["statuses"].append(e["status"])
            return {"groups": list(groups.values()), "accounts": [{**dict(a), **self.remainder(db, a)} for a in db.execute("SELECT * FROM voice_usage_accounts")],
                "coefficients": [dict(c) for c in db.execute("SELECT * FROM voice_usage_coefficients")],
                "adjustments": [dict(a) for a in db.execute("SELECT * FROM voice_usage_adjustments ORDER BY id DESC LIMIT 100")]}
