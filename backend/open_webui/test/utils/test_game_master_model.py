"""The Game Master's storage: sessions, the journal and portraits, through real SQL.

These run against the throwaway test container's own empty database. Every test
uses a user and chat id of its own, so none can see another's rows. The restart
tidy-up changes rows whoever owns them, so it is tested on an engine of its own.
"""

import json
import time
from uuid import uuid4

import pytest
from sqlalchemy import create_engine

from open_webui.internal.db import get_db
from open_webui.models import game_master as model
from open_webui.models.game_master import (
    DEFAULT_CONFIG,
    INTERRUPTED_PORTRAIT,
    GameMaster,
    GMJournal,
    GMPortrait,
    GMSession,
    fail_interrupted_portraits,
)


@pytest.fixture
def user_id():
    return f"user-{uuid4()}"


@pytest.fixture
def chat_id():
    return f"chat-{uuid4()}"


def add_entries(user_id, chat_id, *entries):
    """Entries in order, far enough apart that their millisecond stamps differ."""
    added = []
    for fields in entries:
        added.append(GameMaster.add_entry(user_id, chat_id, **fields))
        time.sleep(0.003)
    return added


# --- sessions -----------------------------------------------------------------------


def test_a_chat_has_no_session_until_one_is_saved(user_id, chat_id):
    assert GameMaster.get_session(user_id, chat_id) is None
    session = GameMaster.update_session(user_id, chat_id)
    assert session.enabled is False and session.config == DEFAULT_CONFIG
    assert GameMaster.get_session(user_id, chat_id) == session
    # Another user cannot read it.
    assert GameMaster.get_session("someone-else", chat_id) is None


def test_settings_are_patched_one_key_at_a_time(user_id, chat_id):
    GameMaster.update_session(user_id, chat_id, enabled=True, config={"agenda": "a slow betrayal"})
    session = GameMaster.update_session(user_id, chat_id, config={"cadence": 3})
    assert session.enabled is True
    assert session.config == {**DEFAULT_CONFIG, "agenda": "a slow betrayal", "cadence": 3}
    # Switching off keeps the settings.
    off = GameMaster.update_session(user_id, chat_id, enabled=False)
    assert off.enabled is False and off.config == session.config


def test_settings_out_of_range_fall_back_to_the_defaults(user_id, chat_id):
    session = GameMaster.update_session(
        user_id,
        chat_id,
        config={"cadence": 9, "intensity": "x", "model": 5, "agenda": None, "unknown": "dropped"},
    )
    assert session.config == DEFAULT_CONFIG
    assert GameMaster.update_session(user_id, chat_id, config={"auto_portraits": None}).config[
        "auto_portraits"
    ] is True
    assert GameMaster.update_session(user_id, chat_id, config={"auto_portraits": False}).config[
        "auto_portraits"
    ] is False


def test_a_session_stored_before_newer_settings_existed_still_loads(user_id, chat_id):
    # As written before cadence, portraits and the model setting were added, and one
    # whose JSON was damaged.
    with get_db() as db:
        db.add(GMSession(chat_id=chat_id, user_id=user_id, enabled=True,
                         config='{"agenda": "a heist", "intensity": "ruthless"}',
                         created_at=1, updated_at=1))
        db.add(GMSession(chat_id=chat_id + "-b", user_id=user_id, enabled=True,
                         config="not json", created_at=1, updated_at=1))
        db.commit()
    old = GameMaster.get_session(user_id, chat_id)
    assert old.enabled is True
    assert old.config == {**DEFAULT_CONFIG, "agenda": "a heist", "intensity": "ruthless"}
    assert GameMaster.get_session(user_id, chat_id + "-b").config == DEFAULT_CONFIG


# --- the journal --------------------------------------------------------------------


def test_the_index_lists_passes_oldest_first_and_says_which_carry_a_plan(user_id, chat_id):
    good, failed = add_entries(
        user_id,
        chat_id,
        {"message_id": "a1", "kind": "turn", "state": {"premise": "p"}, "note": "hold"},
        {"message_id": "a2", "kind": "consult", "error": "boom"},
    )
    assert GameMaster.get_entry_index(user_id, chat_id) == [
        {"id": good.id, "message_id": "a1", "created_at": good.created_at, "error": "",
         "has_state": True, "kind": "turn"},
        {"id": failed.id, "message_id": "a2", "created_at": failed.created_at, "error": "boom",
         "has_state": False, "kind": "consult"},
    ]
    assert good.created_at < failed.created_at
    # Milliseconds, which is what telling a reply from the pass after it relies on.
    assert abs(good.created_at - time.time() * 1000) < 60_000
    assert GameMaster.get_entry_index(user_id, "another-chat") == []


def test_an_entry_round_trips_every_field_and_an_empty_state_is_still_a_state(user_id, chat_id):
    state = {"npcs": [{"id": "n1", "name": "Marek", "status": "entering"}], "premise": "né"}
    entry = GameMaster.add_entry(
        user_id, chat_id, message_id="a1", kind="reroll", prior_id="e0", reasoning="why",
        model_reasoning="deep", observations=["cave: Sam"], patch={"changes": []}, state=state,
        note="Sam: hold firm.", model="m", tokens=7, duration_ms=1200,
    )
    read = GameMaster.get_entry(user_id, entry.id)
    assert read == entry
    assert (read.kind, read.prior_id, read.state, read.observations) == ("reroll", "e0", state, ["cave: Sam"])
    assert (read.note, read.model, read.tokens, read.duration_ms) == ("Sam: hold firm.", "m", 7, 1200)

    empty = GameMaster.add_entry(user_id, chat_id, message_id="a2", state={})
    assert GameMaster.get_entry(user_id, empty.id).state == {}
    root = GameMaster.add_entry(user_id, chat_id, message_id=None, error="boom")
    assert (root.message_id, root.state, root.kind) == ("", None, "turn")
    index = {e["id"]: e["has_state"] for e in GameMaster.get_entry_index(user_id, chat_id)}
    assert index == {entry.id: True, empty.id: True, root.id: False}


def test_an_entry_belongs_to_its_user(user_id, chat_id):
    entry = GameMaster.add_entry(user_id, chat_id, message_id="a1", state={"premise": "p"})
    assert GameMaster.get_entry("someone-else", entry.id) is None
    assert GameMaster.get_entry(user_id, "no-such-entry") is None
    assert GameMaster.get_journal("someone-else", chat_id) == []


def test_rows_with_missing_or_damaged_json_still_load(user_id, chat_id):
    # Columns as an older version left them: empty strings, and JSON cut short.
    with get_db() as db:
        db.add(GMJournal(id=f"old-{chat_id}", chat_id=chat_id, user_id=user_id, message_id="a1",
                         kind="turn", observations="", patch="", state='{"premise": "p"',
                         note="hold", created_at=5))
        db.add(GMJournal(id=f"odd-{chat_id}", chat_id=chat_id, user_id=user_id, message_id="a2",
                         kind="turn", observations='{"not": "a list"}', patch="[1]", state="[1, 2]",
                         created_at=6))
        db.commit()
    old = GameMaster.get_entry(user_id, f"old-{chat_id}")
    assert (old.observations, old.patch, old.state, old.note) == ([], {}, {}, "hold")
    odd = GameMaster.get_entry(user_id, f"odd-{chat_id}")
    assert (odd.observations, odd.patch, odd.state) == ([], {}, {})
    assert [e.id for e in GameMaster.get_journal(user_id, chat_id)] == [odd.id, old.id]


def test_a_stored_plan_holding_infinity_or_nan_is_read_as_strict_json(user_id, chat_id):
    # Python wrote these without complaint; the browser cannot read them back.
    with get_db() as db:
        db.add(GMJournal(id=f"nan-{chat_id}", chat_id=chat_id, user_id=user_id, message_id="a1",
                         kind="turn", created_at=5,
                         state='{"clocks": [{"id": "c1", "filled": NaN, "size": 6, "odds": 0.5}]}',
                         patch='{"update": {"tension": {"current": Infinity, "target": -Infinity}}}',
                         observations='["fine", 1e999]'))
        db.commit()
    entry = GameMaster.get_entry(user_id, f"nan-{chat_id}")
    assert entry.state == {"clocks": [{"id": "c1", "filled": None, "size": 6, "odds": 0.5}]}
    assert entry.patch == {"update": {"tension": {"current": None, "target": None}}}
    assert entry.observations == ["fine", None]
    json.dumps(entry.model_dump(), allow_nan=False)


def test_the_journal_is_read_newest_first_up_to_a_limit(user_id, chat_id):
    first, second, third = add_entries(
        user_id, chat_id, {"message_id": "a1"}, {"message_id": "a2"}, {"message_id": "a3"}
    )
    assert [e.id for e in GameMaster.get_journal(user_id, chat_id, limit=2)] == [third.id, second.id]
    assert [e.id for e in GameMaster.get_journal(user_id, chat_id)] == [third.id, second.id, first.id]


def test_table_talk_lists_the_newest_answered_exchanges_oldest_first(user_id, chat_id):
    def talk(said, answered):
        return {"kind": "table_talk", "user_message": said, "gm_reply": answered}

    add_entries(
        user_id,
        chat_id,
        talk("one", "first answer"),
        {"kind": "turn", "state": {"premise": "p"}},
        talk("two", "second answer"),
        talk("unanswered", ""),
        talk("three", "third answer"),
    )
    latest = GameMaster.get_table_talk(user_id, chat_id, limit=2)
    assert [(t.user_message, t.gm_reply) for t in latest] == [
        ("two", "second answer"),
        ("three", "third answer"),
    ]
    assert len(GameMaster.get_table_talk(user_id, chat_id)) == 3


# --- portraits ----------------------------------------------------------------------


def test_a_portrait_row_is_made_once_and_then_patched(user_id, chat_id):
    queued = GameMaster.set_portrait(
        user_id, chat_id, "n1", name="Marek", look="grey coat", status="queued", seed=42
    )
    assert (queued.name, queued.status, queued.seed, queued.source) == ("Marek", "queued", "42", "generated")
    ready = GameMaster.set_portrait(user_id, chat_id, "n1", status="ready", file_id="file-1")
    assert (ready.name, ready.look, ready.status, ready.file_id) == ("Marek", "grey coat", "ready", "file-1")
    assert GameMaster.get_portrait(user_id, chat_id, "n1") == ready
    assert GameMaster.get_portraits(user_id, chat_id) == [ready]
    assert GameMaster.get_portrait(user_id, chat_id, "n2") is None
    assert GameMaster.get_portraits("someone-else", chat_id) == []


def test_queueing_a_drawing_makes_the_row_a_generated_portrait_again(user_id, chat_id):
    GameMaster.set_portrait(
        user_id, chat_id, "n1", name="Marek", status="ready", file_id="mine", source="uploaded"
    )
    # Renaming, or any other patch that queues nothing, leaves an upload an upload.
    renamed = GameMaster.set_portrait(user_id, chat_id, "n1", name="Marek the Younger")
    assert (renamed.source, renamed.file_id, renamed.status) == ("uploaded", "mine", "ready")

    queued = GameMaster.set_portrait(user_id, chat_id, "n1", status="queued")
    assert (queued.source, queued.file_id) == ("generated", "mine")
    kept = GameMaster.set_portrait(user_id, chat_id, "n1", status="queued", source="uploaded")
    assert kept.source == "uploaded"


def test_adding_the_later_columns_again_changes_nothing():
    model._add_missing_columns()
    model._add_missing_columns()


# --- portraits interrupted by a restart ---------------------------------------------


def test_portraits_left_waiting_or_drawing_by_a_restart_are_marked_failed():
    # An engine of its own: the tidy-up is not limited to one user or chat.
    engine = create_engine("sqlite://")
    GMPortrait.__table__.create(bind=engine)
    rows = [
        ("p1", "n1", "queued", "", "generated"),
        ("p2", "n2", "running", "", "generated"),
        ("p3", "n3", "ready", "file-3", "generated"),
        ("p4", "n4", "ready", "file-4", "uploaded"),
        ("p5", "n5", "failed", "", "generated"),
    ]
    with engine.begin() as connection:
        connection.execute(
            GMPortrait.__table__.insert(),
            [
                {"id": row_id, "chat_id": "c1", "user_id": "u1", "npc_id": npc_id, "name": "Marek",
                 "look": "grey coat", "status": status, "file_id": file_id, "seed": "1",
                 "error": "old" if status == "failed" else "", "prompt": "a prompt", "source": source,
                 "created_at": 1, "updated_at": 1}
                for row_id, npc_id, status, file_id, source in rows
            ],
        )

    assert fail_interrupted_portraits(bind=engine) == 2

    with engine.connect() as connection:
        found = {row.npc_id: row for row in connection.execute(GMPortrait.__table__.select())}
    for npc_id in ("n1", "n2"):
        assert (found[npc_id].status, found[npc_id].error) == ("failed", INTERRUPTED_PORTRAIT)
        assert found[npc_id].updated_at > 1
        # What it was to be drawn from is kept, for the redraw.
        assert (found[npc_id].name, found[npc_id].look, found[npc_id].prompt) == ("Marek", "grey coat", "a prompt")
    assert (found["n3"].status, found["n3"].file_id, found["n3"].updated_at) == ("ready", "file-3", 1)
    assert (found["n4"].status, found["n4"].source, found["n4"].file_id) == ("ready", "uploaded", "file-4")
    assert (found["n5"].status, found["n5"].error, found["n5"].updated_at) == ("failed", "old", 1)
    # Running it again changes nothing.
    assert fail_interrupted_portraits(bind=engine) == 0
