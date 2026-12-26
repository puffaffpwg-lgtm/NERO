"""Local numeric ledger. No payloads, credentials, response IDs or provider prices."""
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, localcontext, Context
import json
import re
import uuid

from fastapi import APIRouter, Request, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

router = APIRouter(prefix="/internal/ai/usage")
active = ContextVar("usage_observer", default=None)
MAX_COUNT = 10**12


@contextmanager
def precision():
    with localcontext(Context(prec=64)):
        yield


def now():
    return datetime.now(timezone.utc).isoformat()


def number(value):
    # Strings only: preserve decimal precision across JSON/JS/SQLite.
    if not isinstance(value, str) or not re.fullmatch(r"(?:0|[1-9][0-9]{0,14})(?:\.[0-9]{1,12})?", value):
        raise ValueError("invalid_decimal")
    try:
        amount = Decimal(value)
        if not amount.is_finite() or not 0 <= amount <= Decimal("1000000000000"):
            raise ValueError("decimal_out_of_range")
        return amount
    except InvalidOperation:
        raise ValueError("invalid_decimal") from None


def count(value):
    return value if type(value) is int and 0 <= value <= MAX_COUNT else None


def metrics(protocol, data):
    usage = data.get("usage") if isinstance(data, dict) else None
    if protocol == "ollama":
        return count(data.get("prompt_eval_count")), count(data.get("eval_count")), 0, 0
    if not isinstance(usage, dict):
        return None, None, None, None
    i, o = ("prompt_tokens", "completion_tokens") if protocol == "chat_completions" else ("input_tokens", "output_tokens")
    incoming, outgoing = count(usage.get(i)), count(usage.get(o))
    if protocol == "anthropic":
        # Messages input_tokens excludes cache reads and creation. Nested cache
        # creation breakdown duplicates the top-level creation total.
        read = count(usage.get("cache_read_input_tokens", 0))
        write = count(usage.get("cache_creation_input_tokens", 0))
        incoming = incoming + read + write if None not in (incoming, read, write) else None
    else:
        details = usage.get("prompt_tokens_details" if protocol == "chat_completions" else "input_tokens_details")
        read = count(details.get("cached_tokens", 0)) if isinstance(details, dict) else 0
        write = 0  # Cached tokens are already included in input; never add them.
        if incoming is not None and read is not None and read > incoming:
            incoming = None
    if incoming is not None and incoming > MAX_COUNT:
        incoming = None
    return incoming, outgoing, read, write


def observe(protocol, data, *, status="received", messages=None, text=None, estimate=False, event_id=None):
    observer = active.get()
    if observer is not None:
        observer(protocol, data, status, messages, text, estimate, event_id)


@contextmanager
def received(protocol, messages=None, *, estimate=False):
    """One observation per HTTP response, even when parsing/streaming fails."""
    state = {"data": {}, "text": None, "complete": False}
    def update(data=None, text=None, complete=False):
        if isinstance(data, dict):
            if protocol == "anthropic":
                usage = data.get("usage", {})
                state["data"].setdefault("usage", {}).update(usage if isinstance(usage, dict) else {})
            else:
                state["data"] = data
        if text is not None:
            state["text"] = text
        state["complete"] = complete
    try:
        yield update
    finally:
        observe(protocol, state["data"], status="completed" if state["complete"] else "incomplete_or_error",
                messages=messages, text=state["text"], estimate=estimate and state["complete"], event_id=uuid.uuid4().hex)


class Usage:
    def __init__(self, registry):
        self.registry = registry

    def initialize(self):
        with self.registry.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS usage_accounts(provider_id TEXT PRIMARY KEY, balance TEXT NOT NULL,
                    checkpoint INTEGER NOT NULL, updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS usage_coefficients(provider_id TEXT NOT NULL, model_id TEXT NOT NULL,
                    coefficient TEXT NOT NULL, PRIMARY KEY(provider_id,model_id));
                CREATE TABLE IF NOT EXISTS usage_events(seq INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT UNIQUE NOT NULL,
                    provider_id TEXT, model_id TEXT NOT NULL, task TEXT NOT NULL, source TEXT NOT NULL,
                    protocol TEXT NOT NULL, local INTEGER NOT NULL, created_at TEXT NOT NULL,
                    status TEXT NOT NULL, accuracy TEXT NOT NULL, input_tokens INTEGER, output_tokens INTEGER,
                    cache_read_tokens INTEGER, cache_write_tokens INTEGER, cost TEXT, coefficient TEXT);
                CREATE INDEX IF NOT EXISTS usage_events_time ON usage_events(created_at);
                CREATE INDEX IF NOT EXISTS usage_events_provider ON usage_events(provider_id,seq);
                CREATE TABLE IF NOT EXISTS usage_adjustments(id INTEGER PRIMARY KEY AUTOINCREMENT,
                    provider_id TEXT NOT NULL, kind TEXT NOT NULL, amount TEXT NOT NULL,
                    previous_balance TEXT, checkpoint INTEGER NOT NULL, created_at TEXT NOT NULL);
            """)

    @contextmanager
    def scope(self, provider_id, model, task, source, local=False):
        def record(protocol, data, status, messages, text, estimate, event_id):
            self.record(provider_id, model, task, source, local, protocol, data, status=status,
                        messages=messages, text=text, estimate=estimate, event_id=event_id)
        token = active.set(record)
        try:
            yield
        finally:
            active.reset(token)

    @precision()
    def record(self, provider_id, model, task, source, local, protocol, data, *, status="received",
               messages=None, text=None, estimate=False, event_id=None):
        from nero_backend.ai_adapters import looks_like_secret
        if looks_like_secret(model) or any(ord(c) < 32 for c in model):
            model = ""  # Legacy identifiers do not pass through registry validation.
        incoming, outgoing, read, write = metrics(protocol, data)
        accuracy = "exact" if incoming is not None and outgoing is not None else "unknown"
        # A rough text-only heuristic, unrelated to C2's conservative wire cap.
        # Hidden reasoning, tools, images and interrupted responses are unknown.
        if accuracy != "exact" and estimate and isinstance(text, str) and messages and all(
                isinstance(m.get("content"), str) for m in messages):
            if incoming is None:
                incoming = (sum(len(m["content"].encode("utf-8")) + 16 for m in messages) + 3) // 4
            if outgoing is None:
                outgoing = (len(text.encode("utf-8")) + 3) // 4
            accuracy = "estimated"
        with self.registry.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            coefficient = db.execute("SELECT coefficient FROM usage_coefficients WHERE provider_id=? AND model_id=?", (provider_id, model)).fetchone()
            coefficient = coefficient[0] if coefficient else None
            cost = str((incoming + outgoing) * Decimal(coefficient)) if not local and coefficient is not None and accuracy != "unknown" else None
            db.execute("""INSERT OR IGNORE INTO usage_events(event_id,provider_id,model_id,task,source,protocol,local,
                created_at,status,accuracy,input_tokens,output_tokens,cache_read_tokens,cache_write_tokens,cost,coefficient)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (event_id or uuid.uuid4().hex, provider_id, model, task, source,
                protocol, int(local), now(), status, accuracy, incoming, outgoing, read, write, cost, coefficient))

    @staticmethod
    @precision()
    def remainder(db, account):
        balance, unpriced, estimated = Decimal(account["balance"]), 0, False
        for event in db.execute("SELECT cost,accuracy FROM usage_events WHERE provider_id=? AND seq>? AND local=0",
                                (account["provider_id"], account["checkpoint"])):
            if event["cost"] is None:
                unpriced += 1
            else:
                balance -= Decimal(event["cost"])
            estimated |= event["accuracy"] != "exact"
        accuracy = "unknown" if unpriced else "estimated" if estimated else "exact"
        return {"calculated_balance": str(balance), "accuracy": accuracy, "unpriced_requests": unpriced}

    @precision()
    def configure(self, action):
        provider = self.registry.get(action.provider_id)  # Never import/reset a provider.
        with self.registry.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM ai_providers WHERE id=?", (action.provider_id,)).fetchone():
                raise ValueError("provider_missing")
            if action.op == "coefficient":
                known = db.execute("""SELECT 1 FROM ai_task_routes WHERE provider_id=? AND model_id=?
                    UNION SELECT 1 FROM ai_model_checks WHERE provider_id=? AND model_id=?""",
                    (action.provider_id, action.model_id, action.provider_id, action.model_id)).fetchone()
                catalog = db.execute("SELECT models FROM ai_model_catalogs WHERE provider_id=?", (action.provider_id,)).fetchone()
                if not known and action.model_id != json.loads(provider["config"]).get("model_id") and (
                        not catalog or action.model_id not in json.loads(catalog[0])):
                    raise ValueError("model_not_registered")
                db.execute("INSERT OR REPLACE INTO usage_coefficients VALUES(?,?,?)", (action.provider_id, action.model_id, action.value))
                return
            account = db.execute("SELECT * FROM usage_accounts WHERE provider_id=?", (action.provider_id,)).fetchone()
            previous = self.remainder(db, account) if account else None
            checkpoint = db.execute("SELECT COALESCE(MAX(seq),0) FROM usage_events").fetchone()[0]
            if action.op == "top_up":
                if account is None:
                    raise ValueError("balance_not_configured")
                # Preserve uncertainty and the old checkpoint when adding credit.
                balance = Decimal(account["balance"]) + number(action.value)
                current = Decimal(previous["calculated_balance"]) + number(action.value)
                checkpoint = account["checkpoint"]
            else:
                balance = number(action.value)
                current = balance
            if current > Decimal("1000000000000"):
                raise ValueError("balance_limit")
            db.execute("INSERT INTO usage_adjustments(provider_id,kind,amount,previous_balance,checkpoint,created_at) VALUES(?,?,?,?,?,?)",
                       (action.provider_id, action.op, action.value, previous["calculated_balance"] if previous else None, checkpoint, now()))
            db.execute("INSERT OR REPLACE INTO usage_accounts VALUES(?,?,?,?)", (action.provider_id, str(balance), checkpoint, now()))

    @precision()
    def snapshot(self, since, until, provider_id=None, model_id=None, task=None, source=None):
        clauses, params = ["created_at>=?", "created_at<?"], [since, until]
        for key, value in (("provider_id", provider_id), ("model_id", model_id), ("task", task), ("source", source)):
            if value is not None:
                clauses.append(key + "=?")
                params.append(value)
        with self.registry.connect() as db:
            db.execute("BEGIN")  # Coherent stats/balance view while requests finish.
            # Aggregate in SQLite; no transcript access and no raw event endpoint.
            groups = [dict(row) for row in db.execute("""SELECT provider_id,model_id,task,source,protocol,local,accuracy,
                COUNT(*) requests,COUNT(input_tokens) known_input_requests,COUNT(output_tokens) known_output_requests,
                SUM(input_tokens) input_tokens,SUM(output_tokens) output_tokens,
                SUM(cache_read_tokens) cache_read_tokens,SUM(cache_write_tokens) cache_write_tokens,
                COUNT(cost) priced_requests,GROUP_CONCAT(DISTINCT status) statuses
                FROM usage_events WHERE """ + " AND ".join(clauses) + " GROUP BY provider_id,model_id,task,source,protocol,local,accuracy", params)]
            keys = ("provider_id", "model_id", "task", "source", "protocol", "local", "accuracy")
            cost_groups = {}
            for row in db.execute("SELECT provider_id,model_id,task,source,protocol,local,accuracy,cost,COUNT(*) n FROM usage_events WHERE " +
                                  " AND ".join(clauses) + " AND cost IS NOT NULL GROUP BY provider_id,model_id,task,source,protocol,local,accuracy,cost", params):
                key = tuple(row[k] for k in keys)
                cost_groups[key] = cost_groups.get(key, Decimal(0)) + Decimal(row["cost"]) * row["n"]
            for group in groups:
                cost = cost_groups.get(tuple(group[k] for k in keys))
                group["cost"] = str(cost) if cost is not None else None
                group["statuses"] = group["statuses"].split(",")
            accounts = []
            recent = datetime.now(timezone.utc).timestamp() - 7 * 86400
            for account in db.execute("SELECT * FROM usage_accounts"):
                item = {"provider_id": account["provider_id"], **self.remainder(db, account), "updated_at": account["updated_at"]}
                spend, requests, incomplete = Decimal(0), 0, False
                for event in db.execute("SELECT cost FROM usage_events WHERE provider_id=? AND local=0 AND created_at>=?",
                                        (account["provider_id"], datetime.fromtimestamp(recent, timezone.utc).isoformat())):
                    requests += 1
                    if event["cost"] is None:
                        incomplete = True
                    else:
                        spend += Decimal(event["cost"])
                item["forecast"] = {"window_days": 7, "cost_per_day": str(spend / 7) if requests and not incomplete else None, "days_remaining":
                    str(max(Decimal(0), Decimal(item["calculated_balance"])) * 7 / spend) if spend > 0 and item["accuracy"] != "unknown" and not incomplete else None,
                    "accuracy": "unknown" if not requests or incomplete or item["accuracy"] == "unknown" else "estimated"}
                accounts.append(item)
            return {"accounts": accounts, "coefficients": [dict(r) for r in db.execute("SELECT * FROM usage_coefficients")],
                    "adjustments": [dict(r) for r in db.execute("SELECT * FROM usage_adjustments ORDER BY id DESC LIMIT 100")],
                    "groups": groups, "since": since, "until": until, "tts_accounting": "separate_voice_ledger",
                    "voice": self.registry.voice_usage.snapshot(since, until)}


class Configure(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    domain: str = Field(default="llm", pattern=r"^(llm|voice)$")
    unit: str = Field(default="credits", pattern=r"^(credits|billed_character|provider_unit)$")
    basis: str = Field(default="sent_character", pattern=r"^(sent_character|billed_character)$")
    op: str = Field(pattern=r"^(balance|top_up|coefficient)$")
    provider_id: str = Field(min_length=1, max_length=50)
    model_id: str = Field(default="", max_length=200)
    value: str = Field(max_length=30)

    @model_validator(mode="after")
    def voice_units(self):
        if self.domain == "voice" and ("unit" not in self.model_fields_set or (
                self.op == "coefficient" and "basis" not in self.model_fields_set)):
            raise ValueError("explicit_voice_unit_required")
        return self

    @field_validator("value")
    @classmethod
    def decimal_value(cls, value):
        number(value)
        return value

    @field_validator("model_id")
    @classmethod
    def identifier(cls, value):
        from nero_backend.ai_registry import ProviderDraft
        return ProviderDraft.clean_string(value)


@router.post("/configure")
def configure(payload: Configure, request: Request):
    from nero_backend.ai_registry import require_owner
    from nero_backend.ai_adapters import AdapterError
    require_owner(request)
    try:
        if payload.op == "coefficient" and not payload.model_id:
            raise ValueError("model_required")
        ledger = request.app.state.ai_registry.voice_usage if payload.domain == "voice" else request.app.state.ai_registry.usage
        ledger.configure(payload)
        result = {"status": "ok"}
    except (ValueError, AdapterError) as exc:
        result = {"status": exc.code if isinstance(exc, AdapterError) else str(exc)}
    return JSONResponse(result, headers={"Cache-Control": "no-store"})


@router.get("")
def snapshot(request: Request, since: str = "1970-01-01T00:00:00+00:00", until: str | None = None,
             provider_id: str | None = Query(None, max_length=50), model_id: str | None = Query(None, max_length=200),
             task: str | None = Query(None, max_length=30), source: str | None = Query(None, max_length=30)):
    from nero_backend.ai_registry import require_owner
    require_owner(request)
    try:
        start = datetime.fromisoformat(since)
        end = datetime.fromisoformat(until) if until else datetime.now(timezone.utc)
        if start.tzinfo is None or end.tzinfo is None or start >= end:
            raise ValueError()
        result = request.app.state.ai_registry.usage.snapshot(start.astimezone(timezone.utc).isoformat(), end.astimezone(timezone.utc).isoformat(), provider_id, model_id, task, source)
    except ValueError:
        return JSONResponse({"status": "invalid_time_range"}, status_code=422, headers={"Cache-Control": "no-store"})
    return JSONResponse(result, headers={"Cache-Control": "no-store"})
