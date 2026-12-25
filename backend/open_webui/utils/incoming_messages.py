"""Adding messages to a saved chat from the server side: an agent speaking
first, or a scheduled job's prompt and its reply.

Kept free of Open WebUI imports so it can be tested on its own.
"""

import time
import uuid

NO_REPLY = "The model did not reply"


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


def build_user_message(content: str, model: str) -> dict:
    """A prompt as the page would have saved it."""
    return {
        "id": str(uuid.uuid4()),
        "parentId": None,
        "childrenIds": [],
        "role": "user",
        "content": content,
        "timestamp": int(time.time()),
        "models": [model],
    }


def build_reply_placeholder(model: str, model_name: str | None = None) -> dict:
    """The reply to a prompt, saved before the model has answered.

    It has a prompt, so unlike build_message it carries no `incoming` mark and
    the page offers Regenerate on it.
    """
    return {
        "id": str(uuid.uuid4()),
        "parentId": None,
        "childrenIds": [],
        "role": "assistant",
        "content": "",
        "model": model,
        "modelName": model_name or model,
        "modelIdx": 0,
        "timestamp": int(time.time()),
        "done": False,
    }


def branch_to(messages: dict, leaf_id) -> list[dict]:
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
        chat["messages"] = branch_to(history["messages"], history.get("currentId"))


def append_after(chat: dict, message: dict, parent_id) -> dict:
    """Link `message` under `parent_id`, in both directions, and make it current.

    The page walks parentId to draw a chat and childrenIds to move around it, so
    a message missing either link is invisible or unreachable. A parent that is
    None or unknown makes the message a new root. The flat list is kept in step
    because search reads it.
    """
    history = chat.get("history") or {}
    messages = history.get("messages") or {}
    had_tree = bool(messages)

    parent = messages.get(parent_id) if parent_id is not None else None
    if not isinstance(parent, dict):
        parent = None
    message["parentId"] = parent_id if parent is not None else None
    if parent is not None:
        children = parent.get("childrenIds") or []
        if message["id"] not in children:
            parent["childrenIds"] = [*children, message["id"]]

    messages[message["id"]] = message
    chat["history"] = {**history, "messages": messages, "currentId": message["id"]}
    _refresh_flat_list(chat, had_tree)
    return chat


def append_message(chat: dict, message: dict) -> dict:
    """Link `message` after the chat's current message."""
    return append_after(chat, message, (chat.get("history") or {}).get("currentId"))


def append_exchange(chat: dict, user_message: dict, reply: dict, parent_id) -> dict:
    """Add a prompt under `parent_id` and its reply under the prompt."""
    append_after(chat, user_message, parent_id)
    return append_after(chat, reply, user_message["id"])


def heal_chain(history: dict, leaf_id) -> None:
    """Add the links that are missing on the branch ending at `leaf_id`.

    Scheduled jobs used to save their messages with a parentId but without
    listing them in the parent's childrenIds. This only adds what a parentId
    already says; it never moves or removes a message.
    """
    messages = history.get("messages") or {}
    seen, current = set(), leaf_id
    while current is not None and current not in seen:
        node = messages.get(current)
        if not isinstance(node, dict):
            break
        seen.add(current)
        node.setdefault("id", current)
        if not isinstance(node.get("childrenIds"), list):
            node["childrenIds"] = []
        parent_id = node.get("parentId")
        parent = messages.get(parent_id) if parent_id is not None else None
        if isinstance(parent, dict):
            children = parent.get("childrenIds")
            if not isinstance(children, list):
                children = []
            if current not in children:
                parent["childrenIds"] = [*children, current]
        current = parent_id


def is_failed_reply(message) -> bool:
    """True for a reply that never arrived, which nothing should be added after.

    That is a stub with no role (left by a failed run of the old scheduler), or
    an assistant message with nothing in it that either holds an error or was
    never finished.
    """
    if not isinstance(message, dict):
        return False
    role = message.get("role")
    if role is None:
        return True
    if role != "assistant":
        return False
    content = message.get("content")
    has_text = bool(content.strip()) if isinstance(content, str) else bool(content)
    if has_text or message.get("files") or message.get("output"):
        return False
    return bool(message.get("error")) or message.get("done") is not True


def _newest_leaf_id(messages: dict):
    """The latest sound message that nothing else follows, or None."""
    parent_ids = {m.get("parentId") for m in messages.values() if isinstance(m, dict)}
    best_id, best_time = None, None
    for message_id, message in messages.items():
        if not isinstance(message, dict) or is_failed_reply(message):
            continue
        if message_id in parent_ids:
            continue
        stamp = message.get("timestamp")
        stamp = stamp if isinstance(stamp, (int, float)) else 0
        if best_time is None or stamp >= best_time:
            best_id, best_time = message_id, stamp
    return best_id


def usable_leaf_id(history: dict):
    """The message a new prompt should follow, or None for a new root.

    Normally the current message. A failed reply is stepped over together with
    its prompt, so the new prompt starts beside the unanswered one, which is
    what editing and resending does in the page. When the current message is
    unknown, the newest sound leaf is used so the conversation stays on screen.
    """
    messages = history.get("messages") or {}
    current = history.get("currentId")
    if current is None or current not in messages:
        return _newest_leaf_id(messages)

    seen = set()
    while current is not None and current in messages and current not in seen:
        node = messages[current]
        if not is_failed_reply(node):
            return current
        seen.add(current)
        parent_id = node.get("parentId")
        prompt = messages.get(parent_id) if parent_id is not None else None
        if not isinstance(prompt, dict):
            # A failed reply whose prompt is gone says nothing about where the chat was.
            return _newest_leaf_id(messages)
        current = prompt.get("parentId")
    return None


def settle_reply(
    chat: dict,
    user_message: dict,
    reply_id: str,
    *,
    model: str,
    model_name: str | None = None,
    content: str | None = None,
    error: str | None = None,
) -> dict:
    """Write the outcome of a scheduled run onto its reply and return the reply.

    While the model was working, a page that still held the chat from before the
    run may have saved its copy, which has neither the prompt nor the reply. In
    that case both are put back after the chat's latest message, so the reply is
    never left pointing at a parent that no longer exists. Nothing already in
    the chat is changed.
    """
    history = chat.get("history") or {}
    messages = history.get("messages") or {}
    had_tree = bool(messages)
    history = chat["history"] = {**history, "messages": messages}
    prompt_id = user_message["id"]

    stored = messages.get(reply_id)
    stub = None
    if not isinstance(stored, dict) or stored.get("role") is None:
        # Missing, or only the few fields the server writes under the id of a
        # reply it expected to find.
        stub = messages.pop(reply_id, None)
        stub = stub if isinstance(stub, dict) else {}
        if history.get("currentId") == reply_id:
            history["currentId"] = None

    if prompt_id not in messages:
        prompt = {**user_message, "childrenIds": []}
        append_after(chat, prompt, usable_leaf_id(chat["history"]))
    if stub is not None:
        reply = {**build_reply_placeholder(model, model_name), **stub, "id": reply_id}
        reply["childrenIds"] = []
        append_after(chat, reply, prompt_id)

    history = chat["history"]
    messages = history["messages"]
    reply = messages[reply_id]
    for key, value in build_reply_placeholder(model, model_name).items():
        reply.setdefault(key, value)
    reply["id"] = reply_id
    reply["role"] = "assistant"
    reply["parentId"] = prompt_id
    if not isinstance(reply.get("childrenIds"), list):
        reply["childrenIds"] = []

    prompt = messages[prompt_id]
    children = prompt.get("childrenIds")
    if not isinstance(children, list):
        children = []
    if reply_id not in children:
        prompt["childrenIds"] = [*children, reply_id]

    if content:
        reply["content"] = content
        reply.pop("error", None)
    else:
        stored_error = reply.get("error")
        if isinstance(stored_error, dict):
            stored_error = stored_error.get("content")
        reply["content"] = reply.get("content") or ""
        reply["error"] = {"content": str(error or stored_error or NO_REPLY)}
    reply["done"] = True

    # If something has already been said after the reply, the chat stays where it is.
    if not reply["childrenIds"]:
        history["currentId"] = reply_id
    _refresh_flat_list(chat, had_tree)
    return reply
