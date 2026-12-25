"""Chats marked private: the table that records them and the two endpoints over it.

Work mode hides in the browser whatever ids this table returns, so the things
that matter here are that a mark is stored once, comes off cleanly, belongs to
one user only, and cannot be put on a chat the caller does not own.

The table is the real one, in the test container's own empty database. Every
test uses fresh ids, so the order of the tests does not matter.
"""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from open_webui.models.private_chats import PrivateChats
from open_webui.routers import privacy


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid4()}"


@pytest.fixture
def user():
    return SimpleNamespace(id=new_id("user"))


# --- the table ---------------------------------------------------------------


def test_a_new_user_has_no_private_chats():
    assert PrivateChats.get_chat_ids(new_id("user")) == []


def test_marking_twice_stores_the_chat_once():
    user_id, chat_id = new_id("user"), new_id("chat")

    PrivateChats.set_private(user_id, chat_id, True)
    PrivateChats.set_private(user_id, chat_id, True)

    assert PrivateChats.get_chat_ids(user_id) == [chat_id]


def test_unmarking_removes_only_that_chat():
    user_id, kept, removed = new_id("user"), new_id("chat"), new_id("chat")
    PrivateChats.set_private(user_id, kept, True)
    PrivateChats.set_private(user_id, removed, True)

    PrivateChats.set_private(user_id, removed, False)

    assert PrivateChats.get_chat_ids(user_id) == [kept]


def test_unmarking_a_chat_that_was_never_private_does_nothing():
    user_id = new_id("user")

    PrivateChats.set_private(user_id, new_id("chat"), False)

    assert PrivateChats.get_chat_ids(user_id) == []


def test_a_chat_can_be_marked_again_after_unmarking():
    user_id, chat_id = new_id("user"), new_id("chat")
    PrivateChats.set_private(user_id, chat_id, True)
    PrivateChats.set_private(user_id, chat_id, False)

    PrivateChats.set_private(user_id, chat_id, True)

    assert PrivateChats.get_chat_ids(user_id) == [chat_id]


def test_marks_belong_to_one_user():
    alex, sam, chat_id = new_id("user"), new_id("user"), new_id("chat")

    PrivateChats.set_private(alex, chat_id, True)

    assert PrivateChats.get_chat_ids(alex) == [chat_id]
    assert PrivateChats.get_chat_ids(sam) == []

    # The other user unmarking the same id must not touch the first user's mark.
    PrivateChats.set_private(sam, chat_id, False)
    assert PrivateChats.get_chat_ids(alex) == [chat_id]


# --- the endpoints -----------------------------------------------------------


@pytest.fixture(autouse=True)
def announced(monkeypatch):
    """Record what the endpoint tells the user's other pages instead of using the socket."""
    events: list[tuple[dict, bool, dict]] = []

    def get_event_emitter(request_info, update_db=True):
        async def emit(event):
            events.append((request_info, update_db, event))

        return emit

    monkeypatch.setattr(privacy, "get_event_emitter", get_event_emitter)
    return events


@pytest.fixture
def owned_chats(monkeypatch):
    """Stand in for the chat table: the router only asks whether the caller owns the chat."""
    owned: set[tuple[str, str]] = set()
    monkeypatch.setattr(
        privacy.Chats,
        "get_chat_by_id_and_user_id",
        lambda chat_id, user_id: (
            SimpleNamespace(id=chat_id) if (chat_id, user_id) in owned else None
        ),
    )
    return owned


@pytest.mark.anyio
async def test_marking_an_owned_chat_private_lists_it(user, owned_chats):
    chat_id = new_id("chat")
    owned_chats.add((chat_id, user.id))

    result = await privacy.set_chat_private(
        chat_id, privacy.PrivateChatForm(private=True), user
    )

    assert result == {"private": True}
    assert await privacy.list_private_chats(user) == [chat_id]


@pytest.mark.anyio
async def test_unmarking_through_the_endpoint_removes_it(user, owned_chats):
    chat_id = new_id("chat")
    owned_chats.add((chat_id, user.id))
    await privacy.set_chat_private(chat_id, privacy.PrivateChatForm(private=True), user)

    result = await privacy.set_chat_private(
        chat_id, privacy.PrivateChatForm(private=False), user
    )

    assert result == {"private": False}
    assert await privacy.list_private_chats(user) == []


@pytest.mark.anyio
async def test_a_chat_the_caller_does_not_own_is_refused_and_nothing_is_stored(
    user, owned_chats
):
    chat_id = new_id("chat")
    owned_chats.add((chat_id, new_id("user")))  # someone else's chat

    with pytest.raises(HTTPException) as raised:
        await privacy.set_chat_private(
            chat_id, privacy.PrivateChatForm(private=True), user
        )

    assert raised.value.status_code == 404
    assert await privacy.list_private_chats(user) == []


@pytest.mark.anyio
async def test_a_chat_that_does_not_exist_is_refused(user, owned_chats):
    with pytest.raises(HTTPException) as raised:
        await privacy.set_chat_private(
            new_id("chat"), privacy.PrivateChatForm(private=True), user
        )

    assert raised.value.status_code == 404
    assert await privacy.list_private_chats(user) == []


@pytest.mark.anyio
async def test_a_change_is_announced_to_the_users_other_pages(
    user, owned_chats, announced
):
    chat_id = new_id("chat")
    owned_chats.add((chat_id, user.id))

    await privacy.set_chat_private(chat_id, privacy.PrivateChatForm(private=True), user)
    await privacy.set_chat_private(chat_id, privacy.PrivateChatForm(private=False), user)

    target = {"user_id": user.id, "chat_id": chat_id, "message_id": None}
    assert announced == [
        # update_db is False: this event must never be written into a chat.
        (target, False, {"type": "chat:private", "data": {"private": True}}),
        (target, False, {"type": "chat:private", "data": {"private": False}}),
    ]


@pytest.mark.anyio
async def test_a_refused_change_is_not_announced(user, owned_chats, announced):
    with pytest.raises(HTTPException):
        await privacy.set_chat_private(
            new_id("chat"), privacy.PrivateChatForm(private=True), user
        )

    assert announced == []


@pytest.mark.anyio
async def test_the_mark_is_kept_when_the_announcement_fails(
    user, owned_chats, monkeypatch
):
    chat_id = new_id("chat")
    owned_chats.add((chat_id, user.id))

    def broken_emitter(request_info, update_db=True):
        async def emit(event):
            raise RuntimeError("socket is down")

        return emit

    monkeypatch.setattr(privacy, "get_event_emitter", broken_emitter)

    result = await privacy.set_chat_private(
        chat_id, privacy.PrivateChatForm(private=True), user
    )

    assert result == {"private": True}
    assert await privacy.list_private_chats(user) == [chat_id]


@pytest.mark.anyio
async def test_the_real_emitter_sends_the_change_to_the_users_own_room(
    user, owned_chats, monkeypatch
):
    """The image's own emitter, with only the socket send replaced.

    The event names no message, which no other caller does; this shows the
    emitter accepts that and addresses the user's pages only.
    """
    from open_webui.socket import main as socket_main

    sent = []

    async def fake_emit(name, payload, room=None, **kwargs):
        sent.append((name, payload, room))

    monkeypatch.setattr(privacy, "get_event_emitter", socket_main.get_event_emitter)
    monkeypatch.setattr(socket_main.sio, "emit", fake_emit)
    chat_id = new_id("chat")
    owned_chats.add((chat_id, user.id))

    await privacy.set_chat_private(chat_id, privacy.PrivateChatForm(private=True), user)

    assert sent == [
        (
            "events",
            {
                "chat_id": chat_id,
                "message_id": None,
                "data": {"type": "chat:private", "data": {"private": True}},
            },
            f"user:{user.id}",
        )
    ]
