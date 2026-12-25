from open_webui.utils.memory_characters import (
    attribute,
    content_key,
    inferable_names,
    named_in,
    normalize,
)


def test_text_is_compared_as_both_sides_store_it():
    assert normalize("  Sam   hides\nthe key ") == "Sam hides the key"
    assert normalize([{"type": "text", "text": "Sam"}, {"type": "image_url"}]) == "Sam"
    assert normalize('<details type="reasoning">hm</details>Sam') == "Sam"
    assert content_key("Sam  hides") == content_key("Sam hides")
    assert content_key("") is None


def test_parenthetical_names_are_not_inferred():
    assert inferable_names(["Sam", "Alex (A.I.)", " Marek ", "", "Sam"]) == ["Marek", "Sam"]


def test_named_needs_enough_whole_word_mentions():
    text = "Sam waits. sam turns. SAM leaves. Samantha arrives. Alex once."
    assert named_in(text, ["Sam", "Alex", "Samantha"], minimum=3) == ["Sam"]
    assert named_in("Samuel and Samuel and Samuel", ["Sam"]) == []


def test_recorded_memories_take_their_chats_characters():
    memories = [
        ("m1", "c1", "Sam hides the key", None),
        ("m2", "c1", "No such message anywhere", None),
        ("m3", "c9", "Sam waits. Sam turns. Sam leaves.", "jsonl_import"),
        ("m4", "c9", "Alex shrugs.", "jsonl_import"),
        ("m5", "c8", "Nobody is named here.", "jsonl_import"),
    ]
    chat_index = {content_key("Sam hides the key"): "chat-1"}
    chat_characters = {"chat-1": ["Sam", "Alex"]}
    result = attribute(memories, chat_index, chat_characters, ["Sam", "Alex", "Marek (A.I.)"])

    assert result["m1"] == (["Sam", "Alex"], "chat", "chat-1")
    assert result["m2"] == ([], "none", "")
    # A whole imported conversation shares what it names; Alex appears only once.
    assert result["m3"] == (["Sam"], "named", "")
    assert result["m4"] == (["Sam"], "named", "")
    assert result["m5"] == ([], "none", "")


RECORDED = [("m1", "c1", "Sam hides the key", None)]
KEY = content_key("Sam hides the key")


def test_without_previous_links_a_memory_is_matched_by_its_text():
    assert attribute(RECORDED, {KEY: "chat-1"}, {"chat-1": ["Sam"]}, []) == {
        "m1": (["Sam"], "chat", "chat-1")
    }
    assert attribute(RECORDED, {}, {"chat-1": ["Sam"]}, [], previous=None) == {
        "m1": ([], "none", "")
    }
    # Stored as linked to nothing: free to be matched now.
    previous = {"m1": ([], "none", "")}
    assert attribute(RECORDED, {KEY: "chat-1"}, {"chat-1": ["Sam"]}, [], previous=previous) == {
        "m1": (["Sam"], "chat", "chat-1")
    }


def test_a_memory_follows_the_chat_it_was_linked_to_while_that_chat_exists():
    previous = {"m1": (["Sam"], "chat", "chat-1")}
    # The text matches: the chat's characters as they are now.
    assert attribute(RECORDED, {KEY: "chat-1"}, {"chat-1": ["Alex"]}, [], previous=previous) == {
        "m1": (["Alex"], "chat", "chat-1")
    }
    # The message was edited, so nothing matches: still that chat's memory.
    assert attribute(RECORDED, {}, {"chat-1": ["Alex"]}, [], previous=previous) == {
        "m1": (["Alex"], "chat", "chat-1")
    }
    # The same words now also stand in another chat: it does not move there.
    assert attribute(
        RECORDED, {KEY: "chat-2"}, {"chat-1": [], "chat-2": ["Marek"]}, [], previous=previous
    ) == {"m1": ([], "chat", "chat-1")}


def test_a_link_from_a_deleted_chat_is_kept():
    previous = {"m1": (["Sam", "Alex"], "chat", "chat-1")}
    assert attribute(RECORDED, {}, {}, [], previous=previous) == {
        "m1": (["Sam", "Alex"], "chat", "chat-1")
    }
    # Even when another chat holds the same words.
    assert attribute(RECORDED, {KEY: "chat-2"}, {"chat-2": ["Marek"]}, [], previous=previous) == {
        "m1": (["Sam", "Alex"], "chat", "chat-1")
    }


def test_a_deleted_chat_that_named_nobody_gives_way_to_a_chat_with_the_same_words():
    previous = {"m1": ([], "chat", "chat-1")}
    assert attribute(RECORDED, {KEY: "chat-2"}, {"chat-2": ["Marek"]}, [], previous=previous) == {
        "m1": (["Marek"], "chat", "chat-2")
    }
    # With no such chat, which chat it was is still kept.
    assert attribute(RECORDED, {}, {}, [], previous=previous) == {"m1": ([], "chat", "chat-1")}


def test_previous_links_never_decide_an_imported_memory():
    imported = [
        ("m3", "c9", "Sam waits. Sam turns. Sam leaves.", "jsonl_import"),
        ("m5", "c8", "Nobody is named here.", "jsonl_import"),
    ]
    previous = {
        "m3": (["Alex"], "named", ""),
        # Not a state the index writes, but it must not be trusted either way.
        "m5": (["Alex"], "chat", "chat-1"),
    }
    result = attribute(imported, {}, {"chat-1": ["Marek"]}, ["Sam", "Alex"], previous=previous)
    assert result == {"m3": (["Sam"], "named", ""), "m5": ([], "none", "")}
