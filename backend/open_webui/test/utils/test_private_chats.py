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
