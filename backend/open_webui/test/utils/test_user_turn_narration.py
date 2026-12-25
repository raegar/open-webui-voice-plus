from types import SimpleNamespace

from open_webui.models.game_master import GameMaster
from open_webui.models.video_characters import VideoCharacters
from open_webui.utils.user_turn_narration import (
    build_user_turn_narration_note,
    get_player_character_name,
    get_stored_narrate_user_turn,
    inject_user_turn_narration,
)


def test_note_is_appended_to_the_users_latest_message():
    messages = [
        {"role": "system", "content": "You are Sam."},
        {"role": "assistant", "content": "She waits by the door."},
        {"role": "user", "content": "I look at her and say hello."},
    ]

    result = inject_user_turn_narration(messages, "Alex")

    assert result[:2] == messages[:2]
    content = result[2]["content"]
    assert content.startswith("I look at her and say hello.\n\n(OOC: ")
    assert "in the third person as Alex" in content
    assert content.endswith("Do not reply to or mention this note.)")


def test_note_names_the_marked_player_character_and_guards_their_choices():
    note = build_user_turn_narration_note("  Alex ")

    assert "in the third person as Alex," in note
    assert "thoughts or decisions for Alex." in note


def test_without_a_marked_character_the_story_supplies_the_name():
    note = build_user_turn_narration_note("")

    assert "the name the story already uses" in note
    assert 'narrate them as "you" instead' in note
    assert build_user_turn_narration_note(None) == note


def test_nothing_is_added_when_the_user_has_not_just_spoken():
    # Continuing an unfinished reply: the last message is the assistant's.
    messages = [
        {"role": "user", "content": "I wave."},
        {"role": "assistant", "content": "She waves back, and"},
    ]

    assert inject_user_turn_narration([dict(m) for m in messages], "Alex") == messages
    assert inject_user_turn_narration([], "Alex") == []


def test_a_message_with_no_text_has_nothing_to_narrate():
    image = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}
    messages = [{"role": "user", "content": [image]}]

    assert inject_user_turn_narration(messages, "Alex") == [
        {"role": "user", "content": [image]}
    ]
    assert inject_user_turn_narration([{"role": "user", "content": "  "}], "") == [
        {"role": "user", "content": "  "}
    ]


def test_note_joins_the_text_part_of_a_message_with_attachments():
    image = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}
    messages = [
        {"role": "user", "content": [{"type": "text", "text": "I hand her this."}, image]}
    ]

    result = inject_user_turn_narration(messages, "Alex")

    assert result[0]["content"][0]["text"].startswith("I hand her this.\n\n(OOC: ")
    assert result[0]["content"][1] == image


def test_stored_switch_is_read_from_the_chat_params():
    on = SimpleNamespace(chat={"params": {"narrate_user_turn": True}})
    off = SimpleNamespace(chat={"params": {"narrate_user_turn": False}})

    assert get_stored_narrate_user_turn(on) is True
    assert get_stored_narrate_user_turn(off) is False
    # Only a real True counts: a stray string must not switch narration on.
    assert get_stored_narrate_user_turn(
        SimpleNamespace(chat={"params": {"narrate_user_turn": "false"}})
    ) is False
    assert get_stored_narrate_user_turn(SimpleNamespace(chat={})) is False
    assert get_stored_narrate_user_turn(None) is False


def _player_lookup(monkeypatch, session, characters):
    monkeypatch.setattr(GameMaster, "get_session", lambda user_id, chat_id: session)
    monkeypatch.setattr(VideoCharacters, "get_for_chat", lambda user_id, chat_id: characters)


def test_player_character_name_is_the_one_marked_in_the_game_master_panel(monkeypatch):
    session = SimpleNamespace(config={"player_character_id": "c2"})
    characters = [SimpleNamespace(id="c1", name="Sam"), SimpleNamespace(id="c2", name="  Alex ")]
    _player_lookup(monkeypatch, session, characters)

    assert get_player_character_name("u1", "chat1") == "Alex"


def test_player_character_name_is_empty_without_a_session_or_a_marked_character(monkeypatch):
    characters = [SimpleNamespace(id="c1", name="Sam")]

    _player_lookup(monkeypatch, None, characters)
    assert get_player_character_name("u1", "chat1") == ""

    _player_lookup(monkeypatch, SimpleNamespace(config={}), characters)
    assert get_player_character_name("u1", "chat1") == ""

    # Marked, but no longer attached to the chat.
    _player_lookup(monkeypatch, SimpleNamespace(config={"player_character_id": "gone"}), characters)
    assert get_player_character_name("u1", "chat1") == ""


def test_player_character_lookup_never_raises(monkeypatch):
    def broken(user_id, chat_id):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(GameMaster, "get_session", broken)

    assert get_player_character_name("u1", "chat1") == ""
