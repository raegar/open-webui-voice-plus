"""Read and prune the persistent memory pipeline's recorded messages.

The pipeline (persistent-ai-memory, running in the `pipelines` container) records
chat messages into conversations.db and later retrieves them by embedding search to
inject as "long-term memories". Each recorded message is one memory: deleting its
row removes its text and its embedding together, so it can never be retrieved again.

The pipelines container writes this file while we read it. It is a rollback-journal
SQLite database shared over a bind mount; both containers run in Docker's VM, so
SQLite's file locks coordinate them. Every access here is one short transaction with
a busy timeout, and deletion takes the write lock up front.

Deleting is permanent, so the first deletion of each day copies the database aside
first (SQLite's backup API, safe while the pipeline is writing). The newest
BACKUPS_KEPT copies are kept.
"""

import logging
import os
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

from open_webui.utils.memory_characters import MemoryCharacterIndex, attribute

log = logging.getLogger(__name__)

BUSY_TIMEOUT_SECONDS = 15
BACKUPS_KEPT = 3
MAX_PAGE = 200
MAX_BULK_DELETE = 500
DELETE_CHUNK = 500
# One LIKE per word: SQLite refuses an expression deeper than 1000 terms.
MAX_QUERY_WORDS = 50
# rowid breaks ties, so memories that share a timestamp keep one order across pages.
ORDERS = {"newest": "timestamp DESC, rowid DESC", "oldest": "timestamp ASC, rowid ASC"}


def default_db_path() -> str:
    return os.environ.get("MEMORY_BROWSER_DB", "/app/ai_memory/conversations.db")


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def build_filter(
    q: str = "",
    role: str = "",
    source: str = "",
    since: Optional[str] = None,
    until: Optional[str] = None,
    conversation_id: str = "",
    include: Optional[list[str]] = None,
    exclude: Optional[list[str]] = None,
) -> tuple[str, list]:
    """A WHERE clause and its parameters for the given filters.

    since and until are whole days (YYYY-MM-DD), both inclusive. Timestamps are
    stored as ISO strings in UTC, so day boundaries compare as strings.

    include keeps memories linked to any of those characters; exclude drops memories
    linked to any of them. Both read the attached sidecar, as `chars`.
    """
    clauses, params = [], []
    words = q.split()
    # Refused rather than cut short: a dropped word would widen the match, and the
    # same filter chooses what a range delete removes.
    if len(words) > MAX_QUERY_WORDS:
        raise ValueError(f"Search for at most {MAX_QUERY_WORDS} words at a time")
    for word in words:
        clauses.append("content LIKE ? ESCAPE '\\'")
        params.append(f"%{_escape_like(word)}%")
    if role in ("user", "assistant"):
        clauses.append("role = ?")
        params.append(role)
    # No source_type means the filter recorded it from a chat; anything else came in
    # through an importer.
    if source == "recorded":
        clauses.append("(source_type IS NULL OR source_type = '')")
    elif source == "imported":
        clauses.append("(source_type IS NOT NULL AND source_type != '')")
    if since:
        clauses.append("timestamp >= ?")
        params.append(date.fromisoformat(since).isoformat())
    if until:
        clauses.append("timestamp < ?")
        params.append((date.fromisoformat(until) + timedelta(days=1)).isoformat())
    if conversation_id:
        clauses.append("conversation_id = ?")
        params.append(conversation_id)
    for names, operator in ((include, "IN"), (exclude, "NOT IN")):
        names = [n for n in (names or []) if n]
        if names:
            marks = ",".join("?" * len(names))
            clauses.append(
                f"message_id {operator} (SELECT message_id FROM chars.memory_character "
                f"WHERE character IN ({marks}))"
            )
            params.extend(names)
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", params


class MemoryStore:
    def __init__(self, path: Optional[str] = None):
        self.path = path or default_db_path()
        self.characters_index = MemoryCharacterIndex(self.path)

    def _connect(self, attach: bool = True) -> sqlite3.Connection:
        """A connection to the store, with the character sidecar attached as `chars`."""
        if not Path(self.path).is_file():
            raise FileNotFoundError(f"No memory database at {self.path}")
        if attach:
            self.characters_index.connect().close()  # creates it on first use
        connection = sqlite3.connect(self.path, timeout=BUSY_TIMEOUT_SECONDS)
        connection.row_factory = sqlite3.Row
        if attach:
            connection.execute("ATTACH DATABASE ? AS chars", (self.characters_index.path,))
        return connection

    def summary(self) -> dict:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT COUNT(*) AS total, MIN(timestamp) AS first, MAX(timestamp) AS last, "
                "SUM(CASE WHEN source_type IS NULL OR source_type = '' THEN 1 ELSE 0 END) "
                "AS recorded FROM messages"
            ).fetchone()
            characters = [
                {"name": name, "count": count, "inferred": inferred}
                for name, count, inferred in connection.execute(
                    "SELECT c.character, COUNT(*), SUM(CASE WHEN c.how = 'named' THEN 1 ELSE 0 END) "
                    "FROM chars.memory_character c JOIN messages m ON m.message_id = c.message_id "
                    "GROUP BY c.character ORDER BY COUNT(*) DESC, c.character"
                )
            ]
            unindexed = connection.execute(
                "SELECT COUNT(*) FROM messages WHERE message_id NOT IN "
                "(SELECT message_id FROM chars.memory_indexed)"
            ).fetchone()[0]
            return {
                "total": row["total"] or 0,
                "recorded": row["recorded"] or 0,
                "imported": (row["total"] or 0) - (row["recorded"] or 0),
                "first": row["first"],
                "last": row["last"],
                "characters": characters,
                "unindexed": unindexed,
            }
        finally:
            connection.close()

    def sync_characters(self, load_sources: Callable, full: bool = False) -> int:
        """Link memories to characters. Only new memories unless full, which rebuilds
        every link (after attaching characters to old chats, say). Returns how many
        memories were indexed.

        A full rebuild starts from the links stored so far, so a memory keeps the
        chat it was recorded in: links from chats that no longer exist are kept, and
        the others follow their chat's characters as they are now.

        load_sources returns (chat_index, chat_characters, library_names); see
        memory_characters.load_owui_sources.
        """
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT message_id, conversation_id, content, source_type FROM messages"
                + (
                    ""
                    if full
                    else " WHERE message_id NOT IN (SELECT message_id FROM chars.memory_indexed)"
                )
            ).fetchall()
        finally:
            connection.close()
        if not rows:
            return 0
        chat_index, chat_characters, library_names = load_sources()
        attributions = attribute(
            [tuple(row) for row in rows],
            chat_index,
            chat_characters,
            library_names,
            previous=self.characters_index.links() if full else None,
        )
        self.characters_index.save(attributions, replace_all=full)
        return len(attributions)

    def search(
        self, *, order: str = "newest", offset: int = 0, limit: int = 50, **filters
    ) -> dict:
        where, params = build_filter(**filters)
        limit = max(1, min(limit, MAX_PAGE))
        connection = self._connect()
        try:
            total = connection.execute(f"SELECT COUNT(*) FROM messages{where}", params).fetchone()[0]
            rows = connection.execute(
                "SELECT message_id, conversation_id, timestamp, role, content, source_type "
                f"FROM messages{where} ORDER BY {ORDERS.get(order, ORDERS['newest'])} "
                "LIMIT ? OFFSET ?",
                [*params, limit, max(0, offset)],
            ).fetchall()
            ids = [row["message_id"] for row in rows]
            characters: dict[str, list[dict]] = {}
            if ids:
                marks = ",".join("?" * len(ids))
                for message_id, name, how in connection.execute(
                    "SELECT message_id, character, how FROM chars.memory_character "
                    f"WHERE message_id IN ({marks}) ORDER BY character",
                    ids,
                ):
                    characters.setdefault(message_id, []).append({"name": name, "how": how})
        finally:
            connection.close()
        return {
            "total": total,
            "items": [
                {
                    "message_id": row["message_id"],
                    "conversation_id": row["conversation_id"],
                    "timestamp": row["timestamp"],
                    "role": row["role"],
                    "content": row["content"],
                    "source": "imported" if row["source_type"] else "recorded",
                    "characters": characters.get(row["message_id"], []),
                }
                for row in rows
            ],
        }

    def delete(self, message_ids: list[str]) -> dict:
        """Delete messages, then any conversation or session they leave empty."""
        ids = list(dict.fromkeys(i for i in message_ids if isinstance(i, str) and i))
        if not ids:
            return {"deleted": 0, "conversations_removed": 0, "backup": None}
        if len(ids) > MAX_BULK_DELETE:
            raise ValueError(f"At most {MAX_BULK_DELETE} memories can be deleted at once")
        return self._delete_ids(ids)

    def delete_matching(self, expected: int, **filters) -> dict:
        """Delete every memory in a date range, narrowed by any other filters.

        A date is required, so this can never be "delete everything" by accident.
        expected is the count the person confirmed; if the matches have changed since
        (the pipeline recorded more, say) nothing is deleted.
        """
        if not filters.get("since") and not filters.get("until"):
            raise ValueError("Choose a date range to delete")
        where, params = build_filter(**filters)
        connection = self._connect()
        try:
            ids = [
                row[0]
                for row in connection.execute(f"SELECT message_id FROM messages{where}", params)
            ]
        finally:
            connection.close()
        if len(ids) != expected:
            raise ValueError(
                f"{len(ids)} memories match now, not the {expected} you confirmed. "
                "Nothing was deleted; check the list and try again."
            )
        if not ids:
            return {"deleted": 0, "conversations_removed": 0, "backup": None}
        return self._delete_ids(ids)

    def _delete_ids(self, ids: list[str]) -> dict:
        backup = self.backup_if_due()
        connection = self._connect(attach=False)
        try:
            # Take the write lock now rather than part way through.
            connection.execute("BEGIN IMMEDIATE")
            conversations: set[str] = set()
            deleted = 0
            # SQLite caps bound parameters per statement, so large ranges go in chunks.
            for start in range(0, len(ids), DELETE_CHUNK):
                chunk = ids[start : start + DELETE_CHUNK]
                marks = ",".join("?" * len(chunk))
                conversations.update(
                    row[0]
                    for row in connection.execute(
                        f"SELECT DISTINCT conversation_id FROM messages WHERE message_id IN ({marks})",
                        chunk,
                    )
                )
                deleted += connection.execute(
                    f"DELETE FROM messages WHERE message_id IN ({marks})", chunk
                ).rowcount
            removed = 0
            for conversation_id in conversations:
                left = connection.execute(
                    "SELECT 1 FROM messages WHERE conversation_id = ? LIMIT 1", (conversation_id,)
                ).fetchone()
                if left:
                    continue
                session = connection.execute(
                    "SELECT session_id FROM conversations WHERE conversation_id = ?",
                    (conversation_id,),
                ).fetchone()
                removed += connection.execute(
                    "DELETE FROM conversations WHERE conversation_id = ?", (conversation_id,)
                ).rowcount
                if session and not connection.execute(
                    "SELECT 1 FROM conversations WHERE session_id = ? LIMIT 1", (session[0],)
                ).fetchone():
                    connection.execute("DELETE FROM sessions WHERE session_id = ?", (session[0],))
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
        try:
            self.characters_index.forget(ids)
        except sqlite3.Error:
            # The memories are gone, so this must not be reported as a failed delete.
            # Stale link rows are harmless (every reader joins or filters through
            # messages) and the next full relink clears them.
            log.exception("Deleted %d memories but could not drop their character links", deleted)
        return {"deleted": deleted, "conversations_removed": removed, "backup": backup}

    def backup_dir(self) -> Path:
        return Path(self.path).parent / "backups"

    def backup_if_due(self, today: Optional[date] = None) -> Optional[str]:
        """Copy the database aside once per day before deleting. Returns the new
        backup's file name, or None if today's copy already exists."""
        today = today or datetime.now().date()
        folder = self.backup_dir()
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"conversations-{today.strftime('%Y%m%d')}.db"
        if target.exists():
            return None
        source = self._connect(attach=False)
        partial = target.with_suffix(".db.part")
        try:
            destination = sqlite3.connect(partial)
            try:
                source.backup(destination)
            finally:
                destination.close()
        finally:
            source.close()
        partial.replace(target)
        backups = sorted(folder.glob("conversations-*.db"))
        for old in backups[:-BACKUPS_KEPT]:
            old.unlink(missing_ok=True)
        return target.name
