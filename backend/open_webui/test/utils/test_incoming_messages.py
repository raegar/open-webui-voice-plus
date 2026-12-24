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
