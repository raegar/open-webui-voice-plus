"""Storage for the per-chat Game Master: its settings and its journal.

The fork's own tables, like `private_chat`, because the upstream chat model ships
unmodified in the base image. Rows can outlive their chat; an id that matches no
chat is never read, so that is harmless.

Every GM pass writes one journal entry, keyed to the message it reacted to, and a
successful entry carries the GM's full state after that pass. The state that applies
to any point in the conversation is the one on the nearest ancestor message with an
entry, which is what keeps regenerated replies and switched branches from sharing or
double-applying the GM's plans. See docs/game-master-design.md.
"""

import json
import logging
import math
import time
from typing import Any, Optional
from uuid import uuid4

from open_webui.internal.db import Base, engine, get_db
from pydantic import BaseModel
from sqlalchemy import BigInteger, Boolean, Column, Integer, String, Text, inspect, text

log = logging.getLogger(__name__)

INTENSITIES = ("light", "firm", "ruthless")
CADENCES = (1, 2, 3)
DEFAULT_CONFIG = {
    "agenda": "",
    "intensity": "firm",
    "player_character_id": "",
    # Run a turn pass after every Nth reply; table talk and Consult always run.
    "cadence": 1,
    # Generate a portrait when an NPC first comes on stage.
    "auto_portraits": True,
    # The model the GM runs on; "" means the chat's own model, persona stripped.
    "model": "",
}


class GMSession(Base):
    __tablename__ = "gm_session"

    chat_id = Column(String, primary_key=True)
    user_id = Column(String, index=True, nullable=False)
    enabled = Column(Boolean, nullable=False, default=False)
    # JSON object; see DEFAULT_CONFIG.
    config = Column(Text, nullable=False, default="{}")
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)


class GMJournal(Base):
    __tablename__ = "gm_journal"

    id = Column(String, primary_key=True)
    chat_id = Column(String, index=True, nullable=False)
    user_id = Column(String, index=True, nullable=False)
    # The message this pass reacted to; "" is the root, before any message.
    message_id = Column(String, index=True, nullable=False, default="")
    # setup | turn | consult | reroll | table_talk
    kind = Column(String, nullable=False, default="turn")
    # The entry whose state this pass built on, or "" for a fresh campaign. A reroll
    # starts again from the same prior.
    prior_id = Column(String, nullable=False, default="")
    # Table talk: what the player said out of character, and what the GM answered.
    user_message = Column(Text, nullable=False, default="")
    gm_reply = Column(Text, nullable=False, default="")
    reasoning = Column(Text, nullable=False, default="")
    # A reasoning model's own thinking, when the provider returns it separately.
    model_reasoning = Column(Text, nullable=False, default="")
    observations = Column(Text, nullable=False, default="[]")
    patch = Column(Text, nullable=False, default="{}")
    # Full state after this pass, or "" when the pass failed.
    state = Column(Text, nullable=False, default="")
    note = Column(Text, nullable=False, default="")
    model = Column(String, nullable=False, default="")
    tokens = Column(Integer, nullable=False, default=0)
    duration_ms = Column(Integer, nullable=False, default=0)
    error = Column(Text, nullable=False, default="")
    created_at = Column(BigInteger, nullable=False)


class GMSessionModel(BaseModel):
    chat_id: str
    user_id: str
    enabled: bool
    config: dict


class GMJournalModel(BaseModel):
    id: str
    chat_id: str
    message_id: str
    kind: str
    prior_id: str
    user_message: str
    gm_reply: str
    reasoning: str
    model_reasoning: str
    observations: list
    patch: dict
    state: Optional[dict]
    note: str
    model: str
    tokens: int
    duration_ms: int
    error: str
    created_at: int


def _finite(number: str) -> Optional[float]:
    value = float(number)
    return value if math.isfinite(value) else None


def _loads(value: str, fallback: Any) -> Any:
    try:
        # A plan stored with Infinity or NaN in it (Python writes and reads them, JSON
        # has neither) would fail every response that carries it. They read as null.
        parsed = (
            json.loads(value, parse_float=_finite, parse_constant=lambda _: None)
            if value
            else fallback
        )
    except (TypeError, ValueError):
        return fallback
    return parsed if isinstance(parsed, type(fallback)) else fallback


def normalize_config(config: Any) -> dict:
    merged = {**DEFAULT_CONFIG, **(config if isinstance(config, dict) else {})}
    if merged["intensity"] not in INTENSITIES:
        merged["intensity"] = DEFAULT_CONFIG["intensity"]
    if merged["cadence"] not in CADENCES:
        merged["cadence"] = DEFAULT_CONFIG["cadence"]
    merged["auto_portraits"] = merged["auto_portraits"] is not False
    for key in ("agenda", "player_character_id", "model"):
        if not isinstance(merged[key], str):
            merged[key] = ""
    return {key: merged[key] for key in DEFAULT_CONFIG}


def _session_model(row: GMSession) -> GMSessionModel:
    return GMSessionModel(
        chat_id=row.chat_id,
        user_id=row.user_id,
        enabled=bool(row.enabled),
        config=normalize_config(_loads(row.config, {})),
    )


def _journal_model(row: GMJournal) -> GMJournalModel:
    return GMJournalModel(
        id=row.id,
        chat_id=row.chat_id,
        message_id=row.message_id or "",
        kind=row.kind,
        prior_id=row.prior_id or "",
        user_message=row.user_message or "",
        gm_reply=row.gm_reply or "",
        reasoning=row.reasoning or "",
        model_reasoning=row.model_reasoning or "",
        observations=_loads(row.observations, []),
        patch=_loads(row.patch, {}),
        state=_loads(row.state, {}) if row.state else None,
        note=row.note or "",
        model=row.model or "",
        tokens=row.tokens or 0,
        duration_ms=row.duration_ms or 0,
        error=row.error or "",
        created_at=row.created_at,
    )


class GameMasterTable:
    def get_session(self, user_id: str, chat_id: str) -> Optional[GMSessionModel]:
        with get_db() as db:
            row = db.query(GMSession).filter_by(chat_id=chat_id, user_id=user_id).first()
            return _session_model(row) if row else None

    def update_session(
        self,
        user_id: str,
        chat_id: str,
        enabled: Optional[bool] = None,
        config: Optional[dict] = None,
    ) -> GMSessionModel:
        now = int(time.time())
        with get_db() as db:
            row = db.query(GMSession).filter_by(chat_id=chat_id, user_id=user_id).first()
            if not row:
                row = GMSession(
                    chat_id=chat_id,
                    user_id=user_id,
                    enabled=False,
                    config=json.dumps(DEFAULT_CONFIG),
                    created_at=now,
                    updated_at=now,
                )
                db.add(row)
            if enabled is not None:
                row.enabled = enabled
            if config is not None:
                current = normalize_config(_loads(row.config, {}))
                row.config = json.dumps(normalize_config({**current, **config}))
            row.updated_at = now
            db.commit()
            db.refresh(row)
            return _session_model(row)

    def add_entry(self, user_id: str, chat_id: str, **fields) -> GMJournalModel:
        with get_db() as db:
            row = GMJournal(
                id=str(uuid4()),
                chat_id=chat_id,
                user_id=user_id,
                message_id=fields.get("message_id") or "",
                kind=fields.get("kind", "turn"),
                prior_id=fields.get("prior_id") or "",
                user_message=fields.get("user_message", ""),
                gm_reply=fields.get("gm_reply", ""),
                reasoning=fields.get("reasoning", ""),
                model_reasoning=fields.get("model_reasoning", ""),
                observations=json.dumps(fields.get("observations") or []),
                patch=json.dumps(fields.get("patch") or {}),
                state=json.dumps(fields["state"]) if fields.get("state") is not None else "",
                note=fields.get("note", ""),
                model=fields.get("model", ""),
                tokens=int(fields.get("tokens") or 0),
                duration_ms=int(fields.get("duration_ms") or 0),
                error=fields.get("error", ""),
                created_at=int(time.time() * 1000),
            )
            db.add(row)
            db.commit()
            db.refresh(row)
            return _journal_model(row)

    def get_entry_index(self, user_id: str, chat_id: str) -> list[dict]:
        """Light listing for ancestor lookup: no reasoning or state columns."""
        with get_db() as db:
            rows = (
                db.query(
                    GMJournal.id,
                    GMJournal.message_id,
                    GMJournal.created_at,
                    GMJournal.error,
                    GMJournal.state != "",
                    GMJournal.kind,
                )
                .filter_by(chat_id=chat_id, user_id=user_id)
                .order_by(GMJournal.created_at)
                .all()
            )
            return [
                {
                    "id": row[0],
                    "message_id": row[1] or "",
                    "created_at": row[2],
                    "error": row[3] or "",
                    "has_state": bool(row[4]),
                    "kind": row[5],
                }
                for row in rows
            ]

    def get_entry(self, user_id: str, entry_id: str) -> Optional[GMJournalModel]:
        with get_db() as db:
            row = db.query(GMJournal).filter_by(id=entry_id, user_id=user_id).first()
            return _journal_model(row) if row else None

    def get_journal(
        self, user_id: str, chat_id: str, limit: int = 100
    ) -> list[GMJournalModel]:
        with get_db() as db:
            rows = (
                db.query(GMJournal)
                .filter_by(chat_id=chat_id, user_id=user_id)
                .order_by(GMJournal.created_at.desc())
                .limit(limit)
                .all()
            )
            return [_journal_model(row) for row in rows]

    def get_table_talk(self, user_id: str, chat_id: str, limit: int = 8) -> list[GMJournalModel]:
        """The latest out-of-character exchanges, oldest first."""
        with get_db() as db:
            rows = (
                db.query(GMJournal)
                .filter_by(chat_id=chat_id, user_id=user_id, kind="table_talk")
                .filter(GMJournal.gm_reply != "")
                .order_by(GMJournal.created_at.desc())
                .limit(limit)
                .all()
            )
            return [_journal_model(row) for row in reversed(rows)]

    # Portraits ----------------------------------------------------------------

    def get_portraits(self, user_id: str, chat_id: str) -> list["GMPortraitModel"]:
        with get_db() as db:
            rows = db.query(GMPortrait).filter_by(chat_id=chat_id, user_id=user_id).all()
            return [_portrait_model(row) for row in rows]

    def get_portrait(
        self, user_id: str, chat_id: str, npc_id: str
    ) -> Optional["GMPortraitModel"]:
        with get_db() as db:
            row = (
                db.query(GMPortrait)
                .filter_by(chat_id=chat_id, user_id=user_id, npc_id=npc_id)
                .first()
            )
            return _portrait_model(row) if row else None

    def set_portrait(
        self, user_id: str, chat_id: str, npc_id: str, **fields
    ) -> "GMPortraitModel":
        now = int(time.time())
        with get_db() as db:
            row = (
                db.query(GMPortrait)
                .filter_by(chat_id=chat_id, user_id=user_id, npc_id=npc_id)
                .first()
            )
            if not row:
                row = GMPortrait(
                    id=str(uuid4()),
                    chat_id=chat_id,
                    user_id=user_id,
                    npc_id=npc_id,
                    created_at=now,
                )
                db.add(row)
            for key in ("name", "look", "status", "file_id", "seed", "error", "prompt", "source"):
                if fields.get(key) is not None:
                    setattr(row, key, str(fields[key]))
            # Queueing a drawing replaces an uploaded picture, so the row is a generated
            # portrait again unless the caller says otherwise.
            if fields.get("status") == "queued" and fields.get("source") is None:
                row.source = "generated"
            row.updated_at = now
            db.commit()
            db.refresh(row)
            return _portrait_model(row)


class GMPortrait(Base):
    """One NPC's portrait in one chat. Regenerating replaces it in place."""

    __tablename__ = "gm_portrait"

    id = Column(String, primary_key=True)
    chat_id = Column(String, index=True, nullable=False)
    user_id = Column(String, index=True, nullable=False)
    npc_id = Column(String, nullable=False)
    # The name and look it was drawn from, so a changed NPC can be told apart.
    name = Column(Text, nullable=False, default="")
    look = Column(Text, nullable=False, default="")
    # queued | running | ready | failed
    status = Column(String, nullable=False, default="queued")
    file_id = Column(String, nullable=False, default="")
    seed = Column(String, nullable=False, default="")
    error = Column(Text, nullable=False, default="")
    # The image prompt it was drawn from, written for this subject by the chat model.
    prompt = Column(Text, nullable=False, default="")
    # generated | uploaded. An uploaded picture is the player's own choice and stays
    # until they replace it; automatic portraits never draw over it.
    source = Column(String, nullable=False, default="generated")
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)


class GMPortraitModel(BaseModel):
    npc_id: str
    name: str
    look: str
    status: str
    file_id: str
    seed: str
    error: str
    prompt: str
    source: str
    updated_at: int


def _portrait_model(row: GMPortrait) -> GMPortraitModel:
    return GMPortraitModel(
        npc_id=row.npc_id,
        name=row.name or "",
        look=row.look or "",
        status=row.status or "queued",
        file_id=row.file_id or "",
        seed=row.seed or "",
        error=row.error or "",
        prompt=row.prompt or "",
        source=row.source or "generated",
        updated_at=row.updated_at or 0,
    )


# Columns added after a table first shipped; create() skips tables that exist.
ADDED_COLUMNS = {
    "gm_journal": {
        "prior_id": "VARCHAR NOT NULL DEFAULT ''",
        "user_message": "TEXT NOT NULL DEFAULT ''",
        "gm_reply": "TEXT NOT NULL DEFAULT ''",
    },
    "gm_portrait": {
        "prompt": "TEXT NOT NULL DEFAULT ''",
        "source": "VARCHAR NOT NULL DEFAULT 'generated'",
    },
}


def _add_missing_columns() -> None:
    with engine.begin() as connection:
        for table, added in ADDED_COLUMNS.items():
            existing = {c["name"] for c in inspect(engine).get_columns(table)}
            for name, definition in added.items():
                if name not in existing:
                    connection.execute(
                        text(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
                    )


# Shown in the Cast as the reason, next to a working "Regenerate portrait" button.
INTERRUPTED_PORTRAIT = "Interrupted by a restart. Use Regenerate portrait to draw it again."


def fail_interrupted_portraits(bind: Any = None) -> int:
    """Mark portraits a previous run left queued or running as failed.

    Portrait jobs live in process memory, on the video queue, so one that was
    waiting or drawing when the server stopped can never finish. Left alone its row
    reads "Drawing" for good, which keeps Regenerate disabled, stops an automatic
    portrait from being queued and keeps the panel polling. Returns how many rows
    changed. If another process ever imports this module while the app is drawing,
    the row reads failed until the real job finishes and writes its own result.
    """
    with (bind or engine).begin() as connection:
        result = connection.execute(
            text(
                "UPDATE gm_portrait SET status = 'failed', error = :error, updated_at = :now "
                "WHERE status IN ('queued', 'running')"
            ),
            {"error": INTERRUPTED_PORTRAIT, "now": int(time.time())},
        )
        return result.rowcount or 0


GameMaster = GameMasterTable()

GMSession.__table__.create(bind=engine, checkfirst=True)
GMJournal.__table__.create(bind=engine, checkfirst=True)
GMPortrait.__table__.create(bind=engine, checkfirst=True)
_add_missing_columns()

# This module is imported once, as the server starts, before any job can exist.
try:
    interrupted = fail_interrupted_portraits()
    if interrupted:
        log.info("Marked %d interrupted Game Master portrait(s) as failed", interrupted)
except Exception:
    # Never stop the server starting over a tidy-up.
    log.exception("Could not reset interrupted Game Master portraits")
