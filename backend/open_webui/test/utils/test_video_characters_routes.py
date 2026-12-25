"""The character library's routes: which files an entry may point at, and what
may be attached to a chat. The library itself is the container's empty database;
the file store is faked."""

import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from open_webui.models.video_characters import (
    VideoCharacterForm,
    VideoCharacterUpdateForm,
    VideoCharacters,
)
from open_webui.routers import videos


def request(enabled=True):
    config = SimpleNamespace(ENABLE_VIDEO_GENERATION=enabled, USER_PERMISSIONS={})
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(config=config)))


@pytest.fixture
def user():
    return SimpleNamespace(id=f"user-{uuid4()}", role="admin")


@pytest.fixture
def files(monkeypatch, user):
    """The file store: add(file_id, owner) records a file; a missing id is a file
    that was deleted or never existed."""
    owners = {}

    def add(file_id, owner=None):
        owners[file_id] = owner or user.id
        return file_id

    def get_file_by_id(file_id):
        return SimpleNamespace(user_id=owners[file_id]) if file_id in owners else None

    monkeypatch.setattr(videos, "Files", SimpleNamespace(get_file_by_id=get_file_by_id))
    add.remove = owners.pop
    return add


def call(coroutine):
    return asyncio.run(coroutine)


def refused(coroutine):
    with pytest.raises(HTTPException) as raised:
        asyncio.run(coroutine)
    return raised.value.status_code, raised.value.detail


def update(user, character_id, **fields):
    return videos.update_video_character(
        request(), character_id, VideoCharacterUpdateForm(**fields), user
    )


def test_an_entry_is_created_with_the_callers_own_files(user, files):
    files("img-1"), files("voice-1")
    created = call(
        videos.create_video_character(
            request(),
            VideoCharacterForm(name="Alex", image_file_ids=["img-1"], voice_file_id="voice-1"),
            user,
        )
    )
    assert (created.name, created.image_file_ids, created.voice_file_id) == (
        "Alex",
        ["img-1"],
        "voice-1",
    )
    assert [c.id for c in call(videos.list_video_characters(request(), user))] == [created.id]


@pytest.mark.parametrize("field", ["image_file_ids", "voice_file_id"])
def test_an_entry_cannot_point_at_a_file_that_is_missing_or_someone_elses(user, files, field):
    files("theirs", owner="user-other")
    for file_id in ("theirs", "no-such-file"):
        value = [file_id] if field == "image_file_ids" else file_id
        form = VideoCharacterForm(name="Alex", **{field: value})
        assert refused(videos.create_video_character(request(), form, user)) == (
            400,
            "Unknown reference image",
        )
    assert VideoCharacters.get_library(user.id) == []


def test_an_edit_may_keep_reorder_or_drop_a_picture_whose_file_is_gone(user, files):
    """Two dead pictures could not be removed: each removal still listed the other."""
    for file_id in ("img-1", "img-2", "img-3"):
        files(file_id)
    alex = VideoCharacters.insert(
        user.id, VideoCharacterForm(name="Alex", image_file_ids=["img-1", "img-2", "img-3"])
    )
    files.remove("img-1")
    files.remove("img-2")

    reordered = call(update(user, alex.id, image_file_ids=["img-3", "img-2", "img-1"]))
    assert reordered.image_file_ids == ["img-3", "img-2", "img-1"]
    one_gone = call(update(user, alex.id, image_file_ids=["img-3", "img-2"]))
    assert one_gone.image_file_ids == ["img-3", "img-2"]
    # A new picture can be added beside a dead one.
    files("img-4")
    added = call(update(user, alex.id, image_file_ids=["img-3", "img-2", "img-4"]))
    assert added.image_file_ids == ["img-3", "img-2", "img-4"]
    # And an edit that does not mention the pictures is unaffected by them.
    assert call(update(user, alex.id, description="tall")).description == "tall"


def test_a_picture_added_by_an_edit_must_still_be_the_callers(user, files):
    files("img-1")
    files("theirs", owner="user-other")
    alex = VideoCharacters.insert(
        user.id, VideoCharacterForm(name="Alex", image_file_ids=["img-1"])
    )
    for new_id in ("theirs", "no-such-file"):
        assert refused(update(user, alex.id, image_file_ids=["img-1", new_id])) == (
            400,
            "Unknown reference image",
        )
    # A picture that was dropped is new again when it comes back.
    files("img-2")
    call(update(user, alex.id, image_file_ids=["img-2"]))
    files.remove("img-1")
    assert refused(update(user, alex.id, image_file_ids=["img-2", "img-1"]))[0] == 400
    assert VideoCharacters.get_by_id(user.id, alex.id).image_file_ids == ["img-2"]


def test_a_voice_is_checked_when_it_changes_and_not_when_it_stays(user, files):
    files("voice-1")
    files("theirs", owner="user-other")
    alex = VideoCharacters.insert(user.id, VideoCharacterForm(name="Alex", voice_file_id="voice-1"))
    files.remove("voice-1")
    # The page sends the whole entry back; the dead voice it already had is not a reason to refuse.
    kept = call(update(user, alex.id, name="Alexander", voice_file_id="voice-1"))
    assert (kept.name, kept.voice_file_id) == ("Alexander", "voice-1")
    for new_id in ("theirs", "no-such-file"):
        assert refused(update(user, alex.id, voice_file_id=new_id)) == (
            400,
            "Unknown reference image",
        )
    files("voice-2")
    assert call(update(user, alex.id, voice_file_id="voice-2")).voice_file_id == "voice-2"
    assert call(update(user, alex.id, voice_file_id="")).voice_file_id == ""


def test_editing_an_entry_that_is_not_the_callers_answers_not_found(user, files):
    files("img-1")
    not_found = (404, "Character not found")
    assert refused(update(user, "no-such-id", name="x")) == not_found
    # Not found comes first, whatever else the request holds.
    assert refused(update(user, "no-such-id", image_file_ids=["no-such-file"])) == not_found
    theirs = VideoCharacters.insert("user-other", VideoCharacterForm(name="Marek"))
    assert refused(update(user, theirs.id, name="x")) == not_found
    assert VideoCharacters.get_by_id("user-other", theirs.id).name == "Marek"


def test_an_outfit_names_one_of_the_callers_entries_and_never_itself(user, files):
    alex = VideoCharacters.insert(user.id, VideoCharacterForm(name="Alex"))
    coat = VideoCharacters.insert(user.id, VideoCharacterForm(name="Winter coat", kind="outfit"))
    assert call(update(user, coat.id, applies_to_id=alex.id)).applies_to_id == alex.id
    assert refused(update(user, coat.id, applies_to_id=coat.id)) == (
        400,
        "An outfit cannot apply to itself",
    )
    assert refused(update(user, coat.id, applies_to_id="no-such-id")) == (
        400,
        "Unknown character for this outfit",
    )


def test_an_outfit_is_worn_not_attached(user, files):
    chat_id = f"chat-{uuid4()}"
    alex = VideoCharacters.insert(user.id, VideoCharacterForm(name="Alex"))
    coat = VideoCharacters.insert(user.id, VideoCharacterForm(name="Winter coat", kind="outfit"))
    assert call(videos.attach_video_character(request(), chat_id, alex.id, user)) == {
        "attached": True
    }
    assert refused(videos.attach_video_character(request(), chat_id, coat.id, user)) == (
        400,
        "Outfits are worn by a character, not attached alone",
    )
    assert refused(videos.attach_video_character(request(), chat_id, "no-such-id", user)) == (
        404,
        "Character not found",
    )
    outfit = videos.VideoCharacterOutfitForm(outfit_id=coat.id)
    assert call(
        videos.set_video_character_outfit(request(), chat_id, alex.id, outfit, user)
    ) == {"updated": True}
    # Only an outfit can be worn.
    not_an_outfit = videos.VideoCharacterOutfitForm(outfit_id=alex.id)
    assert refused(
        videos.set_video_character_outfit(request(), chat_id, alex.id, not_an_outfit, user)
    ) == (400, "Unknown outfit")
    (attached,) = call(videos.list_chat_video_characters(request(), chat_id, user))
    assert (attached.name, attached.outfit.name) == ("Alex", "Winter coat")


def test_the_character_routes_are_closed_when_video_generation_is_off(user, files):
    closed = request(enabled=False)
    alex = VideoCharacters.insert(user.id, VideoCharacterForm(name="Alex"))
    attempts = [
        videos.list_video_characters(closed, user),
        videos.list_chat_video_characters(closed, "chat-1", user),
        videos.create_video_character(closed, VideoCharacterForm(name="Sam"), user),
        videos.update_video_character(closed, alex.id, VideoCharacterUpdateForm(name="x"), user),
        videos.attach_video_character(closed, "chat-1", alex.id, user),
        videos.detach_video_character(closed, "chat-1", alex.id, user),
        videos.delete_video_character(closed, alex.id, user),
    ]
    for attempt in attempts:
        assert refused(attempt)[0] == 403
    assert [c.name for c in VideoCharacters.get_library(user.id)] == ["Alex"]
