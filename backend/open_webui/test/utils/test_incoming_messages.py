from open_webui.utils.incoming_messages import append_message, build_message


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
