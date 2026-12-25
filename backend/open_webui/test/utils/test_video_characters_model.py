"""The character library's storage rules: who is attached to a chat and in what
order, what they wear, and what happens to chats when a library entry goes.

These run against the throwaway container's own empty database. Every test uses
a user id of its own, so none can see another's rows.
"""

from contextlib import contextmanager
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

from open_webui.internal.db import get_db
from open_webui.models import video_characters
from open_webui.models.video_characters import (
    VideoCharacter,
    VideoCharacterForm,
    VideoCharacterUpdateForm,
    VideoCharacters,
    VideoChatCharacter,
)


@pytest.fixture
def user_id():
    return f"user-{uuid4()}"


@pytest.fixture
def chat_id():
    return f"chat-{uuid4()}"


def add(user_id, name, **fields):
    return VideoCharacters.insert(user_id, VideoCharacterForm(name=name, **fields))


def names(characters):
    return [character.name for character in characters]


def links(user_id, chat_id):
    with get_db() as db:
        rows = db.query(VideoChatCharacter).filter_by(user_id=user_id, chat_id=chat_id).all()
        return {row.character_id: (row.position, row.outfit_id, row.state) for row in rows}


# --- the library ----------------------------------------------------------------


def test_a_new_entry_is_tidied_and_keeps_at_most_three_pictures(user_id):
    alex = add(
        user_id,
        "  Alex ",
        description="  tall, dark hair \n",
        image_file_ids=["a", "b", "c", "d"],
        voice_file_id="voice-1",
    )
    assert (alex.name, alex.description) == ("Alex", "tall, dark hair")
    assert alex.image_file_ids == ["a", "b", "c"]
    assert (alex.kind, alex.voice_file_id, alex.private, alex.archived) == (
        "character",
        "voice-1",
        False,
        False,
    )
    assert VideoCharacters.get_by_id(user_id, alex.id) == alex


def test_the_library_is_one_users_and_in_name_order(user_id):
    other_user = f"user-{uuid4()}"
    add(user_id, "Sam")
    add(user_id, "Alex")
    marek = add(other_user, "Marek")
    assert names(VideoCharacters.get_library(user_id)) == ["Alex", "Sam"]
    assert names(VideoCharacters.get_library(other_user)) == ["Marek"]
    # Another user's entry cannot be read, changed or deleted by id.
    assert VideoCharacters.get_by_id(user_id, marek.id) is None
    assert VideoCharacters.update(user_id, marek.id, VideoCharacterUpdateForm(name="x")) is None
    assert VideoCharacters.delete(user_id, marek.id) is False
    assert VideoCharacters.get_by_id(other_user, marek.id).name == "Marek"


def test_an_update_changes_only_the_fields_it_names(user_id):
    alex = add(user_id, "Alex", description="tall", image_file_ids=["a"], voice_file_id="v")
    updated = VideoCharacters.update(
        user_id, alex.id, VideoCharacterUpdateForm(description="  taller  ", private=True)
    )
    assert (updated.name, updated.description, updated.private) == ("Alex", "taller", True)
    assert (updated.image_file_ids, updated.voice_file_id) == (["a"], "v")
    # An empty value is a value: this is how a voice or the pictures are removed.
    cleared = VideoCharacters.update(
        user_id, alex.id, VideoCharacterUpdateForm(voice_file_id="", image_file_ids=[])
    )
    assert (cleared.voice_file_id, cleared.image_file_ids) == ("", [])
    capped = VideoCharacters.update(
        user_id, alex.id, VideoCharacterUpdateForm(image_file_ids=["1", "2", "3", "4"])
    )
    assert capped.image_file_ids == ["1", "2", "3"]
    assert VideoCharacters.update(user_id, "no-such-id", VideoCharacterUpdateForm(name="x")) is None


# --- attaching to a chat ------------------------------------------------------------


def test_characters_come_back_in_the_order_they_were_attached(user_id, chat_id):
    # Attached against name order, so the order cannot be the library's.
    sam, alex, marek = add(user_id, "Sam"), add(user_id, "Alex"), add(user_id, "Marek")
    for character in (sam, alex, marek):
        assert VideoCharacters.attach(user_id, chat_id, character.id) is True
    assert names(VideoCharacters.get_for_chat(user_id, chat_id)) == ["Sam", "Alex", "Marek"]
    assert [links(user_id, chat_id)[c.id][0] for c in (sam, alex, marek)] == [0, 1, 2]
    assert VideoCharacters.get_for_chat(user_id, f"chat-{uuid4()}") == []


def test_attaching_twice_keeps_one_link_and_its_place(user_id, chat_id):
    alex, sam = add(user_id, "Alex"), add(user_id, "Sam")
    VideoCharacters.attach(user_id, chat_id, alex.id)
    VideoCharacters.attach(user_id, chat_id, sam.id)
    assert VideoCharacters.attach(user_id, chat_id, alex.id) is True
    assert names(VideoCharacters.get_for_chat(user_id, chat_id)) == ["Alex", "Sam"]
    assert len(links(user_id, chat_id)) == 2


def test_a_character_attached_later_never_jumps_ahead_of_one_already_there(user_id, chat_id):
    """The first profile in the order is the persona the model plays, so the order
    has to stay the order of attaching however many have come and gone."""
    alex, sam, marek = add(user_id, "Alex"), add(user_id, "Sam"), add(user_id, "Marek")
    for character in (alex, sam, marek):
        VideoCharacters.attach(user_id, chat_id, character.id)
    VideoCharacters.detach(user_id, chat_id, alex.id)
    VideoCharacters.detach(user_id, chat_id, sam.id)
    # Marek has been here all along; Alex comes back after him.
    VideoCharacters.attach(user_id, chat_id, alex.id)
    assert names(VideoCharacters.get_for_chat(user_id, chat_id)) == ["Marek", "Alex"]
    VideoCharacters.attach(user_id, chat_id, sam.id)
    assert names(VideoCharacters.get_for_chat(user_id, chat_id)) == ["Marek", "Alex", "Sam"]
    positions = [links(user_id, chat_id)[c.id][0] for c in (marek, alex, sam)]
    assert positions == sorted(set(positions))


def test_only_the_callers_own_entries_can_be_attached(user_id, chat_id):
    theirs = add(f"user-{uuid4()}", "Marek")
    assert VideoCharacters.attach(user_id, chat_id, theirs.id) is False
    assert VideoCharacters.attach(user_id, chat_id, "no-such-id") is False
    assert links(user_id, chat_id) == {}


def test_detaching_removes_one_character_from_one_chat(user_id, chat_id):
    other_chat = f"chat-{uuid4()}"
    alex, sam = add(user_id, "Alex"), add(user_id, "Sam")
    for chat in (chat_id, other_chat):
        VideoCharacters.attach(user_id, chat, alex.id)
        VideoCharacters.attach(user_id, chat, sam.id)
    assert VideoCharacters.detach(user_id, chat_id, alex.id) is True
    assert VideoCharacters.detach(user_id, chat_id, alex.id) is False
    assert names(VideoCharacters.get_for_chat(user_id, chat_id)) == ["Sam"]
    assert names(VideoCharacters.get_for_chat(user_id, other_chat)) == ["Alex", "Sam"]


def test_state_is_kept_per_chat_and_only_for_an_attached_character(user_id, chat_id):
    other_chat = f"chat-{uuid4()}"
    alex = add(user_id, "Alex")
    assert VideoCharacters.set_state(user_id, chat_id, alex.id, "a red coat") is False
    VideoCharacters.attach(user_id, chat_id, alex.id)
    VideoCharacters.attach(user_id, other_chat, alex.id)
    assert VideoCharacters.set_state(user_id, chat_id, alex.id, "  a red coat \n") is True
    assert VideoCharacters.get_for_chat(user_id, chat_id)[0].state == "a red coat"
    assert VideoCharacters.get_for_chat(user_id, other_chat)[0].state == ""
    # A library listing has no chat, so no state.
    assert VideoCharacters.get_by_id(user_id, alex.id).state == ""


# --- outfits ----------------------------------------------------------------------


def test_a_worn_outfit_comes_back_with_its_wearer(user_id, chat_id):
    alex = add(user_id, "Alex")
    coat = add(user_id, "Winter coat", kind="outfit", description="long grey wool", image_file_ids=["c"])
    VideoCharacters.attach(user_id, chat_id, alex.id)
    assert VideoCharacters.set_outfit(user_id, f"chat-{uuid4()}", alex.id, coat.id) is False
    assert VideoCharacters.set_outfit(user_id, chat_id, alex.id, coat.id) is True
    (worn,) = VideoCharacters.get_for_chat(user_id, chat_id)
    assert worn.outfit.model_dump() == {
        "id": coat.id,
        "name": "Winter coat",
        "description": "long grey wool",
        "image_file_ids": ["c"],
    }
    assert VideoCharacters.set_outfit(user_id, chat_id, alex.id, "") is True
    assert VideoCharacters.get_for_chat(user_id, chat_id)[0].outfit is None


def test_an_outfit_change_is_reported_once(user_id, chat_id):
    alex, sam = add(user_id, "Alex"), add(user_id, "Sam")
    coat = add(user_id, "Winter coat", kind="outfit")
    VideoCharacters.attach(user_id, chat_id, alex.id)
    VideoCharacters.attach(user_id, chat_id, sam.id)
    assert VideoCharacters.take_outfit_changes(user_id, chat_id) == set()
    VideoCharacters.set_outfit(user_id, chat_id, alex.id, coat.id)
    assert VideoCharacters.take_outfit_changes(user_id, chat_id) == {alex.id}
    assert VideoCharacters.take_outfit_changes(user_id, chat_id) == set()
    # Taking it off again is a change too.
    VideoCharacters.set_outfit(user_id, chat_id, alex.id, "")
    assert VideoCharacters.take_outfit_changes(user_id, chat_id) == {alex.id}


def test_changing_an_outfit_and_changing_back_reports_nothing(user_id, chat_id):
    alex = add(user_id, "Alex")
    coat, dress = add(user_id, "Winter coat", kind="outfit"), add(user_id, "Dress", kind="outfit")
    VideoCharacters.attach(user_id, chat_id, alex.id)
    VideoCharacters.set_outfit(user_id, chat_id, alex.id, coat.id)
    VideoCharacters.take_outfit_changes(user_id, chat_id)
    VideoCharacters.set_outfit(user_id, chat_id, alex.id, dress.id)
    VideoCharacters.set_outfit(user_id, chat_id, alex.id, "")
    VideoCharacters.set_outfit(user_id, chat_id, alex.id, coat.id)
    assert VideoCharacters.take_outfit_changes(user_id, chat_id) == set()
    # Setting the outfit already worn is no change at all.
    VideoCharacters.set_outfit(user_id, chat_id, alex.id, coat.id)
    assert VideoCharacters.take_outfit_changes(user_id, chat_id) == set()


def test_an_entry_that_is_no_longer_an_outfit_is_no_longer_worn(user_id, chat_id):
    alex = add(user_id, "Alex")
    coat = add(user_id, "Winter coat", kind="outfit")
    VideoCharacters.attach(user_id, chat_id, alex.id)
    VideoCharacters.set_outfit(user_id, chat_id, alex.id, coat.id)
    VideoCharacters.update(user_id, coat.id, VideoCharacterUpdateForm(kind="location"))
    assert VideoCharacters.get_for_chat(user_id, chat_id)[0].outfit is None
    # Switched back (the kind menu saves on change), it is worn again.
    VideoCharacters.update(user_id, coat.id, VideoCharacterUpdateForm(kind="outfit"))
    assert VideoCharacters.get_for_chat(user_id, chat_id)[0].outfit.id == coat.id


def test_an_attached_entry_switched_to_outfit_leaves_the_cast_until_switched_back(
    user_id, chat_id
):
    """It could not be detached (the picker lists no outfits), yet it counted
    against the chat's picture budget and went to scene video with no wearer."""
    alex, sam = add(user_id, "Alex"), add(user_id, "Sam")
    VideoCharacters.attach(user_id, chat_id, alex.id)
    VideoCharacters.attach(user_id, chat_id, sam.id)
    VideoCharacters.set_state(user_id, chat_id, alex.id, "a red coat")
    VideoCharacters.update(user_id, alex.id, VideoCharacterUpdateForm(kind="outfit"))
    assert names(VideoCharacters.get_for_chat(user_id, chat_id)) == ["Sam"]
    # Nothing was thrown away: a mis-click on the kind menu is undone by clicking back.
    VideoCharacters.update(user_id, alex.id, VideoCharacterUpdateForm(kind="character"))
    cast = VideoCharacters.get_for_chat(user_id, chat_id)
    assert names(cast) == ["Alex", "Sam"]
    assert cast[0].state == "a red coat"


def test_a_location_is_attached_like_a_character(user_id, chat_id):
    harbour = add(user_id, "The harbour", kind="location")
    VideoCharacters.attach(user_id, chat_id, harbour.id)
    (attached,) = VideoCharacters.get_for_chat(user_id, chat_id)
    assert (attached.name, attached.kind) == ("The harbour", "location")


# --- deleting ----------------------------------------------------------------------


def test_deleting_a_character_detaches_it_everywhere(user_id, chat_id):
    other_chat = f"chat-{uuid4()}"
    alex, sam = add(user_id, "Alex"), add(user_id, "Sam")
    for chat in (chat_id, other_chat):
        VideoCharacters.attach(user_id, chat, alex.id)
        VideoCharacters.attach(user_id, chat, sam.id)
    assert VideoCharacters.delete(user_id, alex.id) is True
    assert VideoCharacters.delete(user_id, alex.id) is False
    assert names(VideoCharacters.get_for_chat(user_id, chat_id)) == ["Sam"]
    assert names(VideoCharacters.get_for_chat(user_id, other_chat)) == ["Sam"]
    assert names(VideoCharacters.get_library(user_id)) == ["Sam"]


def test_deleting_an_outfit_puts_its_wearers_back_in_their_own_clothes(user_id, chat_id):
    alex, sam = add(user_id, "Alex"), add(user_id, "Sam")
    coat, dress = add(user_id, "Winter coat", kind="outfit"), add(user_id, "Dress", kind="outfit")
    VideoCharacters.attach(user_id, chat_id, alex.id)
    VideoCharacters.attach(user_id, chat_id, sam.id)
    VideoCharacters.set_outfit(user_id, chat_id, alex.id, coat.id)
    VideoCharacters.set_outfit(user_id, chat_id, sam.id, dress.id)
    VideoCharacters.set_state(user_id, chat_id, alex.id, "collar up")
    assert VideoCharacters.delete(user_id, coat.id) is True
    alex_now, sam_now = VideoCharacters.get_for_chat(user_id, chat_id)
    assert (alex_now.outfit, alex_now.state) == (None, "collar up")
    assert sam_now.outfit.id == dress.id
    assert links(user_id, chat_id)[alex.id][1] == ""


# --- start-up migrations ----------------------------------------------------------


def test_a_chat_scoped_character_becomes_a_library_entry_attached_to_that_chat(user_id, chat_id):
    """Before the library existed a character belonged to one chat."""
    legacy = add(user_id, "Marek")
    with get_db() as db:
        db.query(VideoCharacter).filter_by(id=legacy.id).update({"chat_id": chat_id, "position": 4})
        db.commit()
    video_characters._migrate_chat_scoped_characters()
    assert links(user_id, chat_id) == {legacy.id: (4, "", "")}
    with get_db() as db:
        assert db.query(VideoCharacter).filter_by(id=legacy.id).one().chat_id == ""
    # Running it again finds nothing left to convert.
    video_characters._migrate_chat_scoped_characters()
    assert len(links(user_id, chat_id)) == 1
    assert names(VideoCharacters.get_for_chat(user_id, chat_id)) == ["Marek"]


def attach_directly(user_id, chat_id, character_id, position):
    """A link as older versions made them, for outfits too."""
    with get_db() as db:
        db.add(
            VideoChatCharacter(
                id=str(uuid4()),
                user_id=user_id,
                chat_id=chat_id,
                character_id=character_id,
                position=position,
                created_at=1,
            )
        )
        db.commit()


def test_an_outfit_attached_on_its_own_is_put_on_its_wearer(user_id, chat_id):
    alex = add(user_id, "Alex")
    coat = add(user_id, "Winter coat", kind="outfit", applies_to_id=alex.id)
    VideoCharacters.attach(user_id, chat_id, alex.id)
    attach_directly(user_id, chat_id, coat.id, 1)
    video_characters._migrate_outfit_attachments()
    assert links(user_id, chat_id) == {alex.id: (0, coat.id, "")}
    (worn,) = VideoCharacters.get_for_chat(user_id, chat_id)
    assert (worn.name, worn.outfit.name) == ("Alex", "Winter coat")
    video_characters._migrate_outfit_attachments()
    assert links(user_id, chat_id) == {alex.id: (0, coat.id, "")}


def test_an_attached_outfit_with_no_wearer_in_the_chat_is_just_detached(user_id, chat_id):
    alex, sam = add(user_id, "Alex"), add(user_id, "Sam")
    # Its wearer is not in this chat, and a second outfit names nobody.
    coat = add(user_id, "Winter coat", kind="outfit", applies_to_id=alex.id)
    dress = add(user_id, "Dress", kind="outfit")
    VideoCharacters.attach(user_id, chat_id, sam.id)
    attach_directly(user_id, chat_id, coat.id, 1)
    attach_directly(user_id, chat_id, dress.id, 2)
    video_characters._migrate_outfit_attachments()
    assert links(user_id, chat_id) == {sam.id: (0, "", "")}


def test_an_outfit_already_chosen_in_the_chat_is_not_replaced(user_id, chat_id):
    alex = add(user_id, "Alex")
    coat = add(user_id, "Winter coat", kind="outfit", applies_to_id=alex.id)
    dress = add(user_id, "Dress", kind="outfit")
    VideoCharacters.attach(user_id, chat_id, alex.id)
    VideoCharacters.set_outfit(user_id, chat_id, alex.id, dress.id)
    attach_directly(user_id, chat_id, coat.id, 1)
    video_characters._migrate_outfit_attachments()
    assert links(user_id, chat_id)[alex.id][1] == dress.id
    assert len(links(user_id, chat_id)) == 1


LEGACY_SCHEMA = [
    """CREATE TABLE video_character (
        id VARCHAR PRIMARY KEY, user_id VARCHAR NOT NULL, chat_id VARCHAR NOT NULL,
        name TEXT NOT NULL, description TEXT NOT NULL, image_file_ids TEXT NOT NULL,
        position INTEGER NOT NULL, created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL)""",
    """CREATE TABLE video_chat_character (
        id VARCHAR PRIMARY KEY, user_id VARCHAR NOT NULL, chat_id VARCHAR NOT NULL,
        character_id VARCHAR NOT NULL, position INTEGER NOT NULL, created_at BIGINT NOT NULL)""",
    """INSERT INTO video_character VALUES
        ('c-1', 'user-1', 'chat-1', 'Marek', 'a grey overcoat', '["a"]', 0, 1, 1)""",
]


@pytest.fixture
def legacy_database(monkeypatch, tmp_path):
    """The two tables as they first shipped, holding one character, in a file of
    their own. The module's engine and sessions point at it for the test."""
    legacy_engine = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    with legacy_engine.begin() as connection:
        for statement in LEGACY_SCHEMA:
            connection.execute(text(statement))

    @contextmanager
    def legacy_db():
        with Session(legacy_engine) as session:
            yield session

    monkeypatch.setattr(video_characters, "engine", legacy_engine)
    monkeypatch.setattr(video_characters, "get_db", legacy_db)
    yield legacy_engine
    legacy_engine.dispose()


def columns(engine, table):
    return {column["name"] for column in inspect(engine).get_columns(table)}


def test_a_database_from_the_first_version_gains_the_newer_columns(legacy_database):
    before = columns(legacy_database, "video_character")
    video_characters._add_missing_columns()
    assert columns(legacy_database, "video_character") - before == {
        "voice_file_id",
        "kind",
        "applies_to_id",
        "private",
        "archived",
    }
    assert {"state", "outfit_id", "pending_outfit_from"} <= columns(
        legacy_database, "video_chat_character"
    )
    # Every column the code reads now exists, and a second run changes nothing.
    assert columns(legacy_database, "video_character") == set(VideoCharacter.__table__.columns.keys())
    assert columns(legacy_database, "video_chat_character") == set(
        VideoChatCharacter.__table__.columns.keys()
    )
    video_characters._add_missing_columns()
    assert columns(legacy_database, "video_character") == set(VideoCharacter.__table__.columns.keys())


def test_a_character_from_the_first_version_still_reads_after_the_upgrade(legacy_database):
    video_characters._add_missing_columns()
    video_characters._migrate_chat_scoped_characters()
    video_characters._migrate_outfit_attachments()
    (marek,) = VideoCharacters.get_for_chat("user-1", "chat-1")
    assert (marek.name, marek.description, marek.image_file_ids) == (
        "Marek",
        "a grey overcoat",
        ["a"],
    )
    assert (marek.kind, marek.voice_file_id, marek.private, marek.archived, marek.outfit) == (
        "character",
        "",
        False,
        False,
        None,
    )
    assert names(VideoCharacters.get_library("user-1")) == ["Marek"]


# --- the forms ----------------------------------------------------------------------


def test_the_forms_accept_what_the_page_sends():
    assert VideoCharacterForm(name="Alex").kind == "character"
    assert VideoCharacterUpdateForm().name is None
    assert VideoCharacterUpdateForm(name=None, kind="outfit").kind == "outfit"
    for bad in ({"name": ""}, {"name": "x" * 201}, {"name": "Alex", "kind": "vehicle"}):
        with pytest.raises(ValidationError):
            VideoCharacterForm(**bad)
    with pytest.raises(ValidationError):
        VideoCharacterUpdateForm(name="")


def test_a_name_is_trimmed_before_it_is_checked():
    assert VideoCharacterForm(name="  Alex ").name == "Alex"
    assert VideoCharacterUpdateForm(name="\tSam\n").name == "Sam"
    assert VideoCharacterForm(name=" " + "x" * 200 + " ").name == "x" * 200
    # Only spaces used to pass the length check and be stored as an empty name.
    for blank in ("   ", "\t\n", ""):
        with pytest.raises(ValidationError):
            VideoCharacterForm(name=blank)
        with pytest.raises(ValidationError):
            VideoCharacterUpdateForm(name=blank)
    # Leaving the name out of an update is still fine, and other types still fail.
    assert VideoCharacterUpdateForm(description="x").name is None
    with pytest.raises(ValidationError):
        VideoCharacterForm(name=7)
