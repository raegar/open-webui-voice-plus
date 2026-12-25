import copy

from open_webui.utils.incoming_messages import (
    NO_REPLY,
    append_after,
    append_exchange,
    append_message,
    build_message,
    build_reply_placeholder,
    build_user_message,
    heal_chain,
    is_failed_reply,
    settle_reply,
    usable_leaf_id,
)


def test_first_message_becomes_the_root():
    message = build_message("Hello", "agent")
    chat = append_message({"title": "t"}, message)
    assert chat["title"] == "t"
    assert chat["history"]["currentId"] == message["id"]
    assert message["parentId"] is None
    assert message["done"] and message["incoming"] and message["role"] == "assistant"


def test_later_message_is_linked_both_ways_and_keeps_siblings():
    parent = {"id": "p", "parentId": None, "childrenIds": ["old"], "role": "assistant"}
    old = {"id": "old", "parentId": "p", "childrenIds": [], "role": "user"}
    chat = {"history": {"messages": {"p": parent, "old": old}, "currentId": "p"}}
    message = build_message("Again", "agent", "Agent")
    append_message(chat, message)
    messages = chat["history"]["messages"]
    assert messages["p"]["childrenIds"] == ["old", message["id"]]
    assert messages[message["id"]]["parentId"] == "p"
    assert chat["history"]["currentId"] == message["id"]
    assert set(messages) == {"p", "old", message["id"]}


def test_missing_current_message_does_not_lose_the_chat():
    chat = {"history": {"messages": {"a": {"id": "a"}}, "currentId": "gone"}}
    message = build_message("Hi", "agent")
    append_message(chat, message)
    assert message["parentId"] is None
    assert "a" in chat["history"]["messages"]


def test_new_chat_gets_the_flat_list_search_reads():
    message = build_message("Hello", "agent")
    chat = append_message({"title": "t"}, message)
    assert chat["messages"] == [message]


def test_flat_list_is_the_visible_branch_root_first():
    root = {"id": "r", "parentId": None, "childrenIds": ["p"], "role": "user"}
    parent = {"id": "p", "parentId": "r", "childrenIds": ["old"], "role": "assistant"}
    old = {"id": "old", "parentId": "p", "childrenIds": [], "role": "user"}
    chat = {
        "history": {"messages": {"r": root, "p": parent, "old": old}, "currentId": "p"},
        "messages": [{"id": "stale"}],
    }
    message = build_message("Again", "agent")
    append_message(chat, message)
    assert [m["id"] for m in chat["messages"]] == ["r", "p", message["id"]]


def test_flat_list_survives_a_parent_loop():
    a = {"id": "a", "parentId": "b", "childrenIds": ["b"], "role": "user"}
    b = {"id": "b", "parentId": "a", "childrenIds": ["a"], "role": "assistant"}
    chat = {"history": {"messages": {"a": a, "b": b}, "currentId": "b"}}
    message = build_message("Hi", "agent")
    append_message(chat, message)
    assert [m["id"] for m in chat["messages"]] == ["a", "b", message["id"]]


def test_chat_with_only_the_old_flat_list_keeps_it():
    # Such a chat has no tree, so the flat list is the only copy of its conversation.
    legacy = [{"role": "user", "content": "Hi"}, {"role": "assistant", "content": "Hello"}]
    chat = {"messages": list(legacy)}
    append_message(chat, build_message("Later", "agent"))
    assert chat["messages"] == legacy


# --- a scheduled job's prompt and reply ---


def _chain(*ids, current=None):
    """A healthy chat: user, assistant, user, ... linked both ways."""
    messages = {}
    for index, message_id in enumerate(ids):
        messages[message_id] = {
            "id": message_id,
            "parentId": ids[index - 1] if index else None,
            "childrenIds": [ids[index + 1]] if index + 1 < len(ids) else [],
            "role": "user" if index % 2 == 0 else "assistant",
            "content": f"text {message_id}",
            "timestamp": 100 + index,
            **({"done": True} if index % 2 else {}),
        }
    return {"history": {"messages": messages, "currentId": current or ids[-1]}}


def _assert_sound(chat):
    """Every message is whole and every parent link has its matching child link."""
    messages = chat["history"]["messages"]
    for message_id, message in messages.items():
        assert message["id"] == message_id
        assert message["role"] in ("user", "assistant")
        assert isinstance(message["childrenIds"], list)
        parent_id = message["parentId"]
        if parent_id is not None:
            assert message_id in messages[parent_id]["childrenIds"]
        for child_id in message["childrenIds"]:
            assert messages[child_id]["parentId"] == message_id
    assert chat["history"]["currentId"] in messages


def _visible(chat):
    return [m["id"] for m in chat["messages"]]


def test_exchange_after_a_leaf_is_linked_both_ways_and_keeps_siblings():
    chat = _chain("u1", "a1")
    chat["history"]["messages"]["a1"]["childrenIds"] = ["other"]
    chat["history"]["messages"]["other"] = {
        "id": "other", "parentId": "a1", "childrenIds": [], "role": "user", "content": "x",
    }
    prompt = build_user_message("Good morning", "m")
    reply = build_reply_placeholder("m", "Model")
    append_exchange(chat, prompt, reply, "a1")
    messages = chat["history"]["messages"]
    assert messages["a1"]["childrenIds"] == ["other", prompt["id"]]
    assert messages[prompt["id"]]["childrenIds"] == [reply["id"]]
    assert reply["parentId"] == prompt["id"] and prompt["parentId"] == "a1"
    assert chat["history"]["currentId"] == reply["id"]
    assert prompt["models"] == ["m"] and reply["done"] is False and "incoming" not in reply
    assert _visible(chat) == ["u1", "a1", prompt["id"], reply["id"]]
    _assert_sound(chat)


def test_exchange_in_an_empty_chat_starts_at_the_root():
    chat = {"title": "t"}
    prompt = build_user_message("Hello", "m")
    reply = build_reply_placeholder("m")
    append_exchange(chat, prompt, reply, None)
    assert prompt["parentId"] is None
    assert _visible(chat) == [prompt["id"], reply["id"]]
    _assert_sound(chat)


def test_append_after_does_not_list_a_child_twice():
    chat = _chain("u1", "a1")
    message = build_message("Hi", "agent")
    chat["history"]["messages"]["a1"]["childrenIds"] = [message["id"]]
    append_after(chat, message, "a1")
    assert chat["history"]["messages"]["a1"]["childrenIds"] == [message["id"]]


def test_heal_chain_restores_links_the_old_scheduler_left_out():
    chat = _chain("u1", "a1", "u2", "a2")
    messages = chat["history"]["messages"]
    # The old scheduler saved u2 and a2 with a parentId only.
    messages["a1"]["childrenIds"] = ["typed"]
    messages["u2"]["childrenIds"] = []
    del messages["a2"]["childrenIds"]
    messages["typed"] = {"id": "typed", "parentId": "a1", "childrenIds": [], "role": "user"}
    heal_chain(chat["history"], "a2")
    assert messages["a1"]["childrenIds"] == ["typed", "u2"]
    assert messages["u2"]["childrenIds"] == ["a2"]
    assert messages["a2"]["childrenIds"] == []
    _assert_sound(chat)


def test_heal_chain_leaves_a_sound_chain_exactly_as_it_was():
    chat = _chain("u1", "a1", "u2", "a2")
    before = copy.deepcopy(chat)
    heal_chain(chat["history"], "a2")
    assert chat == before


def test_heal_chain_stops_on_a_parent_loop():
    chat = _chain("u1", "a1")
    chat["history"]["messages"]["u1"]["parentId"] = "a1"
    heal_chain(chat["history"], "a1")
    assert set(chat["history"]["messages"]) == {"u1", "a1"}


def test_is_failed_reply():
    assert is_failed_reply({"parentId": "p", "error": {"content": "boom"}})  # old stub
    assert is_failed_reply({"parentId": "p", "model": "m"})  # old stub
    assert is_failed_reply({"role": "assistant", "content": "", "error": {"content": "x"}, "done": True})
    assert is_failed_reply({"role": "assistant", "content": "", "done": False})  # abandoned
    assert is_failed_reply({"role": "assistant", "content": "  "})
    assert not is_failed_reply({"role": "assistant", "content": "Hello"})
    assert not is_failed_reply({"role": "assistant", "content": "Half", "done": False})
    assert not is_failed_reply({"role": "assistant", "content": "", "done": True})
    assert not is_failed_reply({"role": "assistant", "content": "", "files": [{"type": "image"}]})
    assert not is_failed_reply({"role": "user", "content": ""})
    assert not is_failed_reply(None)


def test_usable_leaf_is_the_current_message_of_a_sound_chat():
    assert usable_leaf_id(_chain("u1", "a1")["history"]) == "a1"
    assert usable_leaf_id(_chain("u1", "a1", "u2")["history"]) == "u2"
    assert usable_leaf_id({}) is None


def test_usable_leaf_steps_over_a_failed_exchange():
    chat = _chain("u1", "a1", "u2")
    # What a failed run of the old scheduler left: a stub with no id or role.
    chat["history"]["messages"]["stub"] = {"parentId": "u2", "error": {"content": "boom"}}
    chat["history"]["currentId"] = "stub"
    assert usable_leaf_id(chat["history"]) == "a1"


def test_usable_leaf_steps_over_several_failed_exchanges():
    chat = _chain("u1", "a1", "u2", "a2", "u3", "a3")
    for reply_id in ("a2", "a3"):
        chat["history"]["messages"][reply_id].update(content="", error={"content": "x"})
    assert usable_leaf_id(chat["history"]) == "a1"


def test_failed_exchange_at_the_root_gives_a_new_root():
    chat = _chain("u1", "a1")
    chat["history"]["messages"]["a1"].update(content="", done=False)
    assert usable_leaf_id(chat["history"]) is None


def test_unknown_current_message_falls_back_to_the_newest_sound_leaf():
    chat = _chain("u1", "a1", "u2", "a2")
    messages = chat["history"]["messages"]
    messages["a2"].update(content="", error={"content": "x"})  # failed, so not a place to continue
    messages["side"] = {
        "id": "side", "parentId": "u1", "childrenIds": [], "role": "assistant",
        "content": "older branch", "timestamp": 50, "done": True,
    }
    messages["newer"] = {
        "id": "newer", "parentId": "u1", "childrenIds": [], "role": "assistant",
        "content": "newer branch", "timestamp": 500, "done": True,
    }
    chat["history"]["currentId"] = "gone"
    assert usable_leaf_id(chat["history"]) == "newer"
    chat["history"]["currentId"] = None
    assert usable_leaf_id(chat["history"]) == "newer"


def _run_started(chat, parent_id="a1"):
    prompt = build_user_message("Good morning", "m")
    reply = build_reply_placeholder("m", "Model")
    append_exchange(chat, prompt, reply, parent_id)
    return copy.deepcopy(prompt), reply["id"]


def test_settle_with_content_finishes_the_reply():
    chat = _chain("u1", "a1")
    prompt, reply_id = _run_started(chat)
    reply = settle_reply(chat, prompt, reply_id, model="m", model_name="Model", content="Hello Alex")
    assert reply["content"] == "Hello Alex" and reply["done"] is True and "error" not in reply
    assert chat["history"]["currentId"] == reply_id
    assert _visible(chat) == ["u1", "a1", prompt["id"], reply_id]
    _assert_sound(chat)


def test_settle_with_an_error_leaves_a_whole_reply_the_page_can_regenerate():
    chat = _chain("u1", "a1")
    prompt, reply_id = _run_started(chat)
    reply = settle_reply(chat, prompt, reply_id, model="m", error="Timed out")
    assert reply["content"] == "" and reply["done"] is True
    assert reply["error"] == {"content": "Timed out"}
    assert is_failed_reply(reply)
    _assert_sound(chat)


def test_settle_keeps_the_error_text_the_server_already_stored():
    chat = _chain("u1", "a1")
    prompt, reply_id = _run_started(chat)
    # What upstream merges over the placeholder when the call throws.
    chat["history"]["messages"][reply_id].update(parentId=prompt["id"], error={"content": "refused"})
    reply = settle_reply(chat, prompt, reply_id, model="m")
    assert reply["error"] == {"content": "refused"}
    reply = settle_reply(chat, prompt, reply_id, model="m")
    assert reply["error"] == {"content": "refused"}
    chat = _chain("u1", "a1")
    prompt, reply_id = _run_started(chat)
    assert settle_reply(chat, prompt, reply_id, model="m")["error"] == {"content": NO_REPLY}


def test_settle_does_not_move_a_chat_that_has_gone_on_past_the_reply():
    chat = _chain("u1", "a1")
    prompt, reply_id = _run_started(chat)
    later = build_message("While you were out", "agent")
    append_message(chat, later)
    settle_reply(chat, prompt, reply_id, model="m", content="Hello")
    assert chat["history"]["currentId"] == later["id"]
    assert _visible(chat)[-2:] == [reply_id, later["id"]]
    _assert_sound(chat)


def test_settle_puts_back_an_exchange_a_page_save_wiped_out():
    chat = _chain("u1", "a1")
    before = copy.deepcopy(chat)
    prompt, reply_id = _run_started(chat)
    # The page saved its own copy, and the user had typed one more exchange in it.
    chat = before
    typed = _chain("u1", "a1", "u2", "a2")["history"]
    chat["history"] = typed
    reply = settle_reply(chat, prompt, reply_id, model="m", model_name="Model", content="Hello")
    messages = chat["history"]["messages"]
    assert messages[prompt["id"]]["parentId"] == "a2"
    assert reply["modelName"] == "Model" and reply["content"] == "Hello"
    assert _visible(chat) == ["u1", "a1", "u2", "a2", prompt["id"], reply_id]
    _assert_sound(chat)


def test_settle_repairs_a_stub_the_server_wrote_after_the_wipe():
    chat = _chain("u1", "a1")
    prompt = build_user_message("Good morning", "m")
    reply_id = "reply"
    # The prompt is gone; the server then upserted its few fields and made the stub current.
    chat["history"]["messages"][reply_id] = {"parentId": prompt["id"], "model": "m"}
    chat["history"]["currentId"] = reply_id
    reply = settle_reply(chat, prompt, reply_id, model="m", content="Hello")
    assert reply["role"] == "assistant" and reply["parentId"] == prompt["id"]
    assert _visible(chat) == ["u1", "a1", prompt["id"], reply_id]
    _assert_sound(chat)


def test_settle_never_changes_an_earlier_message():
    chat = _chain("u1", "a1", "u2", "a2")
    earlier = copy.deepcopy(chat["history"]["messages"])
    prompt, reply_id = _run_started(chat, "a2")
    settle_reply(chat, prompt, reply_id, model="m", content="Hello")
    for message_id in ("u1", "a1", "u2"):
        assert chat["history"]["messages"][message_id] == earlier[message_id]
    assert chat["history"]["messages"]["a2"] == {**earlier["a2"], "childrenIds": [prompt["id"]]}
