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


def append_message(chat: dict, message: dict) -> dict:
    """Link `message` after the chat's current message, in both directions.

    The page walks parentId to draw a chat and childrenIds to move around it, so
    a message missing either link is invisible or unreachable.
    """
    history = chat.get("history") or {}
    messages = history.get("messages") or {}

    parent = messages.get(history.get("currentId"))
    message["parentId"] = parent["id"] if parent else None
    if parent:
        parent["childrenIds"] = [*(parent.get("childrenIds") or []), message["id"]]

    messages[message["id"]] = message
    chat["history"] = {**history, "messages": messages, "currentId": message["id"]}
    return chat
