"""Small local SQLite store; it never stores API keys or performs network I/O."""
import hashlib
import os
import sqlite3
import unicodedata
from pathlib import Path
from typing import TypedDict

from nero_backend.identity import LOCAL_PROFILE

class StoredMessage(TypedDict):
    role: str
    content: str

class StoredMemory(TypedDict):
    id: int
    category: str
    fact_key: str
    value: str
    source: str
    subject_id: str
    status: str
    created_by: str
    origin: str
    created_at: str
    updated_at: str
    capture_method: str
    confidence: float | None
    kind: str
    title: str | None
    occurred_at: str | None
    channel_id: str | None


_MEMORY_COLUMNS = "id, category, fact_key, value, source, subject_id, status, created_by, origin, created_at, updated_at, capture_method, confidence, kind, title, occurred_at, channel_id"
_KEY_ALIASES = {"display_name": "name", "first_name": "name", "location": "city", "occupation": "work"}


def canonical_memory_key(key: str) -> str:
    key = key.casefold()
    return _KEY_ALIASES.get(key, key)


def normalized_fact(value: str) -> str:
    text = unicodedata.normalize("NFKC", value).casefold().replace("ё", "е")
    return " ".join("".join(char if char.isalnum() else " " for char in text).split())


def preference_topic(value: str) -> tuple[str, bool]:
    text = normalized_fact(value)
    for prefix in ("мне не нравится ", "мне нравится ", "я не люблю ", "я люблю "):
        if text.startswith(prefix):
            return text[len(prefix):], " не " in prefix
    return text, False


def _auto_fingerprints(key: str, value: str, title: str | None = None) -> tuple[str, str]:
    slot = hashlib.sha256(("slot\0" + canonical_memory_key(key)).encode()).hexdigest()
    topic, _ = preference_topic(value)
    if key.startswith("episode."):
        topic = normalized_fact(title or "") + "\0" + topic
    fact = hashlib.sha256(("value\0" + topic).encode()).hexdigest()
    return slot, fact

def default_database_path() -> Path:
    root = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or str(Path.home() / ".local" / "share")
    return Path(root) / "NERO" / "data" / "nero.sqlite3"

class MessageStore:
    def __init__(self, path: Path | None = None): self.path = path or default_database_path()
    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path) as db:
            db.execute("CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY AUTOINCREMENT, role TEXT NOT NULL CHECK(role IN ('user','assistant')), content TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')))" )
            db.execute("CREATE INDEX IF NOT EXISTS idx_messages_created ON messages(id)")
            db.execute("""
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL CHECK(category IN ('identity', 'preference', 'behavior', 'context')),
                    fact_key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'local',
                    subject_id TEXT NOT NULL DEFAULT 'local-user',
                    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
                    UNIQUE(source, subject_id, fact_key)
                )
            """)
            columns = {row[1] for row in db.execute("PRAGMA table_info(memories)")}
            if "status" not in columns:
                db.execute("ALTER TABLE memories ADD COLUMN status TEXT NOT NULL DEFAULT 'approved'")
            if "created_by" not in columns:
                db.execute("ALTER TABLE memories ADD COLUMN created_by TEXT NOT NULL DEFAULT 'owner'")
            if "origin" not in columns:
                db.execute("ALTER TABLE memories ADD COLUMN origin TEXT NOT NULL DEFAULT 'legacy'")
            if "capture_method" not in columns:
                db.execute("ALTER TABLE memories ADD COLUMN capture_method TEXT NOT NULL DEFAULT 'manual'")
            if "confidence" not in columns:
                db.execute("ALTER TABLE memories ADD COLUMN confidence REAL")
            if "kind" not in columns:
                db.execute("ALTER TABLE memories ADD COLUMN kind TEXT NOT NULL DEFAULT 'personal' CHECK(kind IN ('personal','episode','meme','event','community'))")
            for column in ("title", "occurred_at", "channel_id"):
                if column not in columns:
                    db.execute(f"ALTER TABLE memories ADD COLUMN {column} TEXT")
            db.execute("""
                CREATE TABLE IF NOT EXISTS discord_memory_consent (
                    user_id TEXT PRIMARY KEY,
                    enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
                    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS profile_discord_links (
                    profile_id TEXT PRIMARY KEY,
                    discord_user_id TEXT NOT NULL UNIQUE
                )
            """)
            # The existing consent table also holds the local profile's automatic
            # setting. Discord IDs are numeric and cannot collide with LOCAL_PROFILE.
            consent_columns = {row[1] for row in db.execute("PRAGMA table_info(discord_memory_consent)")}
            if "automatic" not in consent_columns:
                db.execute("ALTER TABLE discord_memory_consent ADD COLUMN automatic INTEGER NOT NULL DEFAULT 0 CHECK(automatic IN (0,1))")
            if "auto_revision" not in consent_columns:
                db.execute("ALTER TABLE discord_memory_consent ADD COLUMN auto_revision INTEGER NOT NULL DEFAULT 0")
            db.execute("""
                CREATE TABLE IF NOT EXISTS memory_auto_blocks (
                    source TEXT NOT NULL, subject_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
                    PRIMARY KEY(source, subject_id, fingerprint)
                )
            """)
            # Separate, default-off consent per exact Discord transcript scope.
            # Never migrate fact consent into permission to store conversation.
            db.execute("""CREATE TABLE IF NOT EXISTS discord_history_consent (
                source TEXT NOT NULL, guild_id TEXT NOT NULL, channel_id TEXT NOT NULL, user_id TEXT NOT NULL,
                enabled INTEGER NOT NULL CHECK(enabled IN (0,1)), revision INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY(source, guild_id, channel_id, user_id))""")
            db.execute("""CREATE TABLE IF NOT EXISTS discord_history_pairs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source TEXT NOT NULL, guild_id TEXT NOT NULL, channel_id TEXT NOT NULL, user_id TEXT NOT NULL,
                user_text TEXT NOT NULL, assistant_text TEXT NOT NULL,
                created_at INTEGER NOT NULL DEFAULT (unixepoch()))""")
            db.execute("CREATE INDEX IF NOT EXISTS idx_discord_history_scope ON discord_history_pairs(source,guild_id,channel_id,user_id,id)")
            db.execute("CREATE INDEX IF NOT EXISTS idx_discord_history_user ON discord_history_pairs(user_id,id)")
            from nero_backend.discord_history import DAYS
            db.execute("DELETE FROM discord_history_pairs WHERE created_at < unixepoch() - ?", (DAYS * 86400,))
    def recent(self, limit: int = 100) -> list[StoredMessage]:
        with sqlite3.connect(self.path) as db:
            rows = db.execute("SELECT role, content FROM messages ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [{"role": role, "content": content} for role, content in reversed(rows)]
    def append(self, messages: list[StoredMessage]) -> None:
        with sqlite3.connect(self.path) as db:
            db.executemany("INSERT INTO messages(role, content) VALUES (?, ?)", [(m["role"], m["content"]) for m in messages])
    def clear(self) -> None:
        with sqlite3.connect(self.path) as db: db.execute("DELETE FROM messages")

    def history_pairs(self):
        """Existing Desktop retention, streamed; no second store or truncation."""
        from nero_backend.context_engine import whole_pairs
        with sqlite3.connect(self.path) as db:
            rows = db.execute("SELECT role, content FROM messages ORDER BY id")
            yield from whole_pairs({"role": role, "content": content} for role, content in rows)

    @staticmethod
    def _discord_history_state(db, scope):
        row = db.execute("SELECT enabled, revision FROM discord_history_consent WHERE source=? AND guild_id=? AND channel_id=? AND user_id=?", scope).fetchone()
        return (bool(row[0]), row[1]) if row else (False, 0)

    def discord_history_state(self, scope):
        from nero_backend.discord_history import checked_scope
        scope = checked_scope(scope)
        with sqlite3.connect(self.path) as db:
            return self._discord_history_state(db, scope)

    def manage_discord_history(self, scope, action, *, confirmed=False):
        from nero_backend.discord_history import checked_scope, DAYS
        scope = checked_scope(scope)
        if action not in {"status", "enable", "disable", "clear"} or (action == "enable" and not confirmed):
            raise ValueError("history_confirmation_required")
        with sqlite3.connect(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM discord_history_pairs WHERE source=? AND guild_id=? AND channel_id=? AND user_id=? AND created_at < unixepoch() - ?", (*scope, DAYS * 86400))
            if action != "status":
                db.execute("""INSERT INTO discord_history_consent(source,guild_id,channel_id,user_id,enabled)
                    VALUES(?,?,?,?,?) ON CONFLICT(source,guild_id,channel_id,user_id)
                    DO UPDATE SET enabled=excluded.enabled, revision=revision+1""", (*scope, action == "enable"))
            if action == "clear":
                db.execute("DELETE FROM discord_history_pairs WHERE source=? AND guild_id=? AND channel_id=? AND user_id=?", scope)
            enabled, revision = self._discord_history_state(db, scope)
            count = db.execute("SELECT COUNT(*) FROM discord_history_pairs WHERE source=? AND guild_id=? AND channel_id=? AND user_id=?", scope).fetchone()[0]
            return {"enabled": enabled, "revision": revision, "pairs": count}

    def discord_history_pairs(self, scope):
        from nero_backend.discord_history import checked_scope, allowed_transcript_pair, DAYS
        scope = checked_scope(scope)
        with sqlite3.connect(self.path) as db:
            # Consent and exact scope are checked in the same read snapshot.
            rows = db.execute("""SELECT h.user_text,h.assistant_text FROM discord_history_pairs h
                JOIN discord_history_consent c USING(source,guild_id,channel_id,user_id)
                WHERE h.source=? AND h.guild_id=? AND h.channel_id=? AND h.user_id=? AND c.enabled=1
                    AND h.created_at >= unixepoch() - ? ORDER BY h.id""", (*scope, DAYS * 86400)).fetchall()
        return [pair for pair in rows if allowed_transcript_pair(*pair)]

    def manage_all_discord_history(self, scope, action):
        from nero_backend.discord_history import checked_scope, DAYS
        user = checked_scope(scope)[3]
        if action not in {"status", "disable", "clear"}:
            raise ValueError("history_enable_requires_exact_scope")
        with sqlite3.connect(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM discord_history_pairs WHERE user_id=? AND created_at < unixepoch()-?", (user, DAYS * 86400))
            if action != "status":
                db.execute("UPDATE discord_history_consent SET enabled=0, revision=revision+1 WHERE user_id=?", (user,))
            if action == "clear":
                db.execute("DELETE FROM discord_history_pairs WHERE user_id=?", (user,))
            enabled = bool(db.execute("SELECT 1 FROM discord_history_consent WHERE user_id=? AND enabled=1 LIMIT 1", (user,)).fetchone())
            count = db.execute("SELECT COUNT(*) FROM discord_history_pairs WHERE user_id=?", (user,)).fetchone()[0]
            return {"enabled": enabled, "pairs": count}

    def append_discord_pair(self, scope, user, assistant, revision):
        from nero_backend.discord_history import checked_scope, allowed_transcript_pair, DAYS, SCOPE_PAIRS, USER_PAIRS
        scope = checked_scope(scope)
        if not allowed_transcript_pair(user, assistant):
            return False
        with sqlite3.connect(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            if self._discord_history_state(db, scope) != (True, revision):
                return False
            db.execute("DELETE FROM discord_history_pairs WHERE user_id=? AND created_at < unixepoch() - ?", (scope[3], DAYS * 86400))
            db.execute("INSERT INTO discord_history_pairs(source,guild_id,channel_id,user_id,user_text,assistant_text) VALUES(?,?,?,?,?,?)", (*scope, user, assistant))
            db.execute("""DELETE FROM discord_history_pairs WHERE id IN (SELECT id FROM discord_history_pairs
                WHERE source=? AND guild_id=? AND channel_id=? AND user_id=? ORDER BY id DESC LIMIT -1 OFFSET ?)""", (*scope, SCOPE_PAIRS))
            db.execute("""DELETE FROM discord_history_pairs WHERE id IN (SELECT id FROM discord_history_pairs
                WHERE user_id=? ORDER BY id DESC LIMIT -1 OFFSET ?)""", (scope[3], USER_PAIRS))
            return True

    def linked_discord_user(self) -> str | None:
        with sqlite3.connect(self.path) as db:
            row = db.execute("SELECT discord_user_id FROM profile_discord_links WHERE profile_id=?", (LOCAL_PROFILE,)).fetchone()
            return row[0] if row else None

    def set_discord_link(self, user_id: str) -> None:
        with sqlite3.connect(self.path) as db:
            db.execute("""
                INSERT INTO profile_discord_links(profile_id, discord_user_id) VALUES (?, ?)
                ON CONFLICT(profile_id) DO UPDATE SET discord_user_id=excluded.discord_user_id
            """, (LOCAL_PROFILE, user_id))

    def unlink_discord(self) -> None:
        with sqlite3.connect(self.path) as db:
            db.execute("DELETE FROM profile_discord_links WHERE profile_id=?", (LOCAL_PROFILE,))

    def discord_memory_consent(self, user_id: str) -> bool:
        with sqlite3.connect(self.path) as db:
            row = db.execute("SELECT enabled FROM discord_memory_consent WHERE user_id=?", (user_id,)).fetchone()
            return bool(row and row[0])

    def set_discord_memory_consent(self, user_id: str, enabled: bool) -> None:
        with sqlite3.connect(self.path) as db:
            db.execute("""
                INSERT INTO discord_memory_consent(user_id, enabled) VALUES (?, ?)
                ON CONFLICT(user_id) DO UPDATE SET enabled=excluded.enabled,
                    automatic=CASE WHEN excluded.enabled=0 THEN 0 ELSE automatic END,
                    auto_revision=auto_revision + 1,
                    updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
            """, (user_id, enabled))

    @staticmethod
    def _auto_revision(db: sqlite3.Connection, user_id: str) -> int | None:
        row = db.execute("SELECT auto_revision FROM discord_memory_consent WHERE user_id=? AND automatic=1 AND (enabled=1 OR user_id=?)",
                         (user_id, LOCAL_PROFILE)).fetchone()
        return row[0] if row else None

    def automatic_memory_revision(self, user_id: str) -> int | None:
        with sqlite3.connect(self.path) as db:
            return self._auto_revision(db, user_id)

    def set_automatic_memory(self, user_id: str, enabled: bool) -> bool:
        with sqlite3.connect(self.path) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT enabled FROM discord_memory_consent WHERE user_id=?", (user_id,)).fetchone()
            if enabled and user_id != LOCAL_PROFILE and not (row and row[0]):
                return False
            db.execute("""
                INSERT INTO discord_memory_consent(user_id, enabled, automatic, auto_revision) VALUES (?, 0, ?, 1)
                ON CONFLICT(user_id) DO UPDATE SET automatic=excluded.automatic, auto_revision=auto_revision + 1,
                    updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
            """, (user_id, enabled))
            return True

    def discord_memory_scopes(self, user_id: str) -> list[str]:
        with sqlite3.connect(self.path) as db:
            rows = db.execute("SELECT DISTINCT subject_id FROM memories WHERE source='discord' AND status='approved' AND subject_id LIKE ? ORDER BY subject_id",
                              (f"discord:%:{user_id}",)).fetchall()
            return [row[0] for row in rows]

    def memories(self, source: str = "local", subject_id: str = LOCAL_PROFILE) -> list[StoredMemory]:
        with sqlite3.connect(self.path) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                f"SELECT {_MEMORY_COLUMNS} FROM memories WHERE source=? AND subject_id=? AND status='approved' ORDER BY id",
                (source, subject_id),
            ).fetchall()
        return [dict(row) for row in rows]

    def pending(self) -> list[StoredMemory]:
        with sqlite3.connect(self.path) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(f"SELECT {_MEMORY_COLUMNS} FROM memories WHERE source='local' AND subject_id=? AND status='pending' ORDER BY id", (LOCAL_PROFILE,)).fetchall()
        return [dict(row) for row in rows]

    def upsert_memory(self, category: str, fact_key: str, value: str, source: str = "local", subject_id: str = "local-user", status: str = "approved", created_by: str = "owner") -> None:
        with sqlite3.connect(self.path) as db:
            db.execute("""
                INSERT INTO memories(category, fact_key, value, source, subject_id, status, created_by)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(source, subject_id, fact_key) DO UPDATE SET
                    category=excluded.category, value=excluded.value,
                        updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
                WHERE memories.status=excluded.status
            """, (category, fact_key, value, source, subject_id, status, created_by))

    def write_memory(self, scope: tuple[str, str], category: str, key: str, value: str, origin: str,
                     *, edit_id: int | None = None, automatic: tuple[int, float] | None = None,
                     kind: str = "personal", title: str | None = None, occurred_at: str | None = None,
                     channel_id: str | None = None, created_by: str = "owner") -> tuple[str, StoredMemory | None]:
        with sqlite3.connect(self.path) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            if automatic is not None:
                revision, confidence = automatic
                user_id = scope[1].rsplit(":", 1)[-1]
                if edit_id is not None or self._auto_revision(db, user_id) != revision:
                    return "not_consented", None
                if db.execute("SELECT 1 FROM memory_auto_blocks WHERE source=? AND subject_id=? AND fingerprint IN (?, ?)",
                              (*scope, *_auto_fingerprints(key, value, title))).fetchone():
                    return "blocked", None
            rows = db.execute(f"SELECT {_MEMORY_COLUMNS} FROM memories WHERE source=? AND subject_id=?", scope).fetchall()
            edited = next((row for row in rows if row["id"] == edit_id and row["status"] == "approved" and row["kind"] == kind), None)
            if edit_id is not None and edited is None:
                return "missing", None
            others = [row for row in rows if row["id"] != edit_id]
            same_key = [row for row in others if canonical_memory_key(row["fact_key"]) == canonical_memory_key(key)]
            same_value = [row for row in others if row["status"] == "approved" and row["category"] == category and row["kind"] == kind
                          and normalized_fact(row["value"]) == normalized_fact(value)
                          and (kind == "personal" or normalized_fact(row["title"] or "") == normalized_fact(title or ""))]
            if same_key:
                if edit_id is None and len(same_key) == 1 and same_key[0] in same_value:
                    return "duplicate", dict(same_key[0])
                return "conflict", None
            if same_value:
                return ("duplicate", dict(same_value[0])) if edit_id is None else ("conflict", None)
            if automatic and category == "preference":
                topic, negative = preference_topic(value)
                for row in others:
                    if row["status"] == "approved" and row["category"] == "preference":
                        previous, was_negative = preference_topic(row["value"])
                        if topic == previous:
                            return ("duplicate", dict(row)) if was_negative == negative else ("conflict", None)
            if edited is None:
                memory_id = db.execute("""INSERT INTO memories(category, fact_key, value, source, subject_id, origin, capture_method, confidence,
                                         kind, title, occurred_at, channel_id, created_by)
                                         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                                       (category, key, value, *scope, origin, "automatic" if automatic else "manual",
                                        confidence if automatic else None, kind, title, occurred_at, channel_id, created_by)).lastrowid
            else:
                memory_id = edit_id
                old_slot, old_fact = _auto_fingerprints(edited["fact_key"], edited["value"], edited["title"])
                new_slot, new_fact = _auto_fingerprints(key, value, title if title is not None else edited["title"])
                self._block_automatic(db, scope, *(old for old, new in ((old_slot, new_slot), (old_fact, new_fact)) if old != new))
                db.execute("""UPDATE memories SET category=?, fact_key=?, value=?, origin=?,
                           capture_method='manual', confidence=NULL, title=COALESCE(?,title), occurred_at=COALESCE(?,occurred_at),
                           updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?""",
                           (category, key, value, origin, title, occurred_at, memory_id))
            return "saved", dict(db.execute(f"SELECT {_MEMORY_COLUMNS} FROM memories WHERE id=?", (memory_id,)).fetchone())

    def set_memory_status(self, memory_id: int, status: str) -> bool:
        with sqlite3.connect(self.path) as db:
            return db.execute("""UPDATE memories SET status=?, updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
                              WHERE id=? AND source='local' AND subject_id=? AND status='pending'""",
                              (status, memory_id, LOCAL_PROFILE)).rowcount == 1

    @staticmethod
    def _block_automatic(db: sqlite3.Connection, scope: tuple[str, str], *fingerprints: str) -> None:
        db.executemany("INSERT OR IGNORE INTO memory_auto_blocks(source, subject_id, fingerprint) VALUES (?, ?, ?)",
                       [(*scope, fingerprint) for fingerprint in fingerprints])

    def delete_memory(self, memory_id: int, scope: tuple[str, str] = ("local", LOCAL_PROFILE), *, kind: str | None = None) -> bool:
        with sqlite3.connect(self.path) as db:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT fact_key, value, title, kind FROM memories WHERE id=? AND source=? AND subject_id=? AND status='approved'", (memory_id, *scope)).fetchone()
            if not row or (kind is not None and row[3] != kind):
                return False
            self._block_automatic(db, scope, *_auto_fingerprints(row[0], row[1], row[2]))
            return db.execute("DELETE FROM memories WHERE id=? AND source=? AND subject_id=? AND status='approved'", (memory_id, *scope)).rowcount == 1
