"""Adding a message to a chat that nobody asked for: an agent speaking first.

Kept free of Open WebUI imports so it can be tested on its own.
"""

import time
import uuid


def build_message(content: str, model: str, model_name: str | None = None) -> dict:
    return {
        "id": str(uuid.uuid4()),
        "parentId": None,
        "childrenIds": [],
        "role": "assistant",
        "content": content,
        "model": model,
        "modelName": model_name or model,
        "modelIdx": 0,
        "timestamp": int(time.time()),
        "done": True,
        # Nobody's prompt produced this, so the page must not offer to regenerate it.
        "incoming": True,
    }


def _branch(messages: dict, leaf_id) -> list[dict]:
    """The visible branch, root first: what the page saves as chat["messages"]."""
    chain, seen, current = [], set(), leaf_id
    while current is not None and current not in seen:
        node = messages.get(current)
        if not isinstance(node, dict):
            break
        seen.add(current)
        chain.append(node)
        current = node.get("parentId")
    chain.reverse()
    return chain


def _refresh_flat_list(chat: dict, had_tree: bool) -> None:
    """Keep chat["messages"] in step with the tree, as the page does on every save.

    Chat search and "regenerate title" read that flat list, not the tree. A chat
    from before the tree existed has only the flat list, which is then the one
    copy of its conversation, so it is left alone.
    """
    if had_tree or not chat.get("messages"):
        history = chat["history"]
        chat["messages"] = _branch(history["messages"], history.get("currentId"))


def append_message(chat: dict, message: dict) -> dict:
    """Link `message` after the chat's current message, in both directions.

    The page walks parentId to draw a chat and childrenIds to move around it, so
    a message missing either link is invisible or unreachable. The flat list is
    kept in step because search reads it.
    """
    history = chat.get("history") or {}
    messages = history.get("messages") or {}
    had_tree = bool(messages)

    parent = messages.get(history.get("currentId"))
    message["parentId"] = parent["id"] if parent else None
    if parent:
        parent["childrenIds"] = [*(parent.get("childrenIds") or []), message["id"]]

    messages[message["id"]] = message
    chat["history"] = {**history, "messages": messages, "currentId": message["id"]}
    _refresh_flat_list(chat, had_tree)
    return chat
