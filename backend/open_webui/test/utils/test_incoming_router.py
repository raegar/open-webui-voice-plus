"""The incoming-messages route, called directly with the database and the socket faked."""

import copy
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from open_webui.routers import incoming_messages as r


class FakeChats:
    def __init__(self):
        self.rows = {}

    def add(self, id, user_id="u1", archived=False, title="Agent"):
        chat = {
            "title": title,
            "history": {
                "currentId": "a1",
                "messages": {
                    "a1": {
                        "id": "a1", "parentId": None, "childrenIds": [], "role": "assistant",
                        "content": "Earlier", "done": True,
                    }
                },
            },
        }
        self.rows[id] = SimpleNamespace(
            id=id, user_id=user_id, title=title, chat=chat, archived=archived
        )
        return self.rows[id]

    def get_chat_by_id_and_user_id(self, id, user_id):
        row = self.rows.get(id)
        if row is None or row.user_id != user_id:
            return None
        return SimpleNamespace(**{**vars(row), "chat": copy.deepcopy(row.chat)})

    def insert_new_chat(self, user_id, form):
        id = f"new-{len(self.rows)}"
        self.rows[id] = SimpleNamespace(
            id=id, user_id=user_id, title=form.chat["title"], chat=form.chat, archived=False
        )
        return self.rows[id]

    def update_chat_by_id(self, id, chat):
        self.rows[id].chat = chat
        return self.rows[id]


class FakePrivateChats:
    def __init__(self):
        self.ids = {}
        self.broken = False

    def get_chat_ids(self, user_id):
        if self.broken:
            raise RuntimeError("database is locked")
        return list(self.ids.get(user_id, []))

    def set_private(self, user_id, chat_id, private):
        assert private is True
        self.ids.setdefault(user_id, []).append(chat_id)


@pytest.fixture
def world(monkeypatch):
    chats, private, events, mirrored = FakeChats(), FakePrivateChats(), [], []
    busy = {"value": False}

    def emitter(request_info, update_db=True):
        async def emit(event):
            events.append((request_info["chat_id"], event["type"], event["data"]))

        return emit

    async def has_active_tasks(redis, chat_id):
        return busy["value"]

    monkeypatch.setattr(r, "Chats", chats)
    monkeypatch.setattr(r, "PrivateChats", private)
    monkeypatch.setattr(r, "ChatMessages", SimpleNamespace(upsert_message=lambda **kw: mirrored.append(kw)))
    monkeypatch.setattr(r, "get_event_emitter", emitter)
    monkeypatch.setattr(r, "has_active_tasks", has_active_tasks)
    return SimpleNamespace(
        chats=chats, private=private, events=events, mirrored=mirrored, busy=busy,
        request=SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(redis=None))),
        user=SimpleNamespace(id="u1"),
    )


async def post(world, **fields):
    form = r.IncomingMessageForm(**{"content": "Hello Alex", "model": "agent", **fields})
    return await r.receive_message(world.request, form, world.user)


@pytest.mark.anyio
async def test_a_message_with_no_chat_starts_one_and_is_announced(world):
    result = await post(world, title="From the agent")
    assert result.created is True
    row = world.chats.rows[result.chat_id]
    assert row.chat["history"]["currentId"] == result.message_id
    assert row.chat["messages"][0]["content"] == "Hello Alex"
    assert world.mirrored == []  # inserting a chat already writes its messages
    assert world.events == [
        (result.chat_id, "chat:message:incoming",
         {"done": True, "content": "Hello Alex", "title": "From the agent"}),
    ]
    assert world.private.ids == {}


@pytest.mark.anyio
async def test_a_message_for_an_open_chat_is_linked_after_its_last_message(world):
    world.chats.add("c1")
    world.private.ids["u1"] = ["c1"]
    result = await post(world, chat_id="c1")
    assert result.created is False and result.chat_id == "c1"
    messages = world.chats.rows["c1"].chat["history"]["messages"]
    assert messages["a1"]["childrenIds"] == [result.message_id]
    assert messages[result.message_id]["parentId"] == "a1"
    assert [m["message_id"] for m in world.mirrored] == [result.message_id]
    # The chat itself is already marked; nothing new to mark or tell.
    assert world.private.ids == {"u1": ["c1"]}
    assert [kind for _, kind, _ in world.events] == ["chat:message:incoming"]


@pytest.mark.anyio
async def test_a_busy_chat_is_refused_and_nothing_is_stored(world):
    world.chats.add("c1")
    before = copy.deepcopy(world.chats.rows["c1"].chat)
    world.busy["value"] = True
    with pytest.raises(HTTPException) as error:
        await post(world, chat_id="c1")
    assert error.value.status_code == 409
    assert world.chats.rows["c1"].chat == before and world.events == []


@pytest.mark.anyio
async def test_a_blank_message_is_refused(world):
    with pytest.raises(HTTPException) as error:
        await post(world, content="   ")
    assert error.value.status_code == 400 and world.chats.rows == {}


@pytest.mark.anyio
async def test_a_chat_started_in_place_of_an_archived_private_one_is_private_too(world):
    world.chats.add("c1", archived=True)
    world.private.ids["u1"] = ["c1"]
    before = copy.deepcopy(world.chats.rows["c1"].chat)

    result = await post(world, chat_id="c1")
    assert result.created is True and result.chat_id != "c1"
    assert world.chats.rows["c1"].chat == before  # the archived chat is untouched
    assert world.private.ids["u1"] == ["c1", result.chat_id]
    # Pages learn the new chat is private before its message is announced.
    assert [(chat_id, kind) for chat_id, kind, _ in world.events] == [
        (result.chat_id, "chat:private"),
        (result.chat_id, "chat:message:incoming"),
    ]
    assert world.events[0][2] == {"private": True}


@pytest.mark.anyio
async def test_a_chat_started_in_place_of_a_deleted_private_one_is_private_too(world):
    world.private.ids["u1"] = ["gone"]  # the mark outlives the chat
    result = await post(world, chat_id="gone")
    assert result.created is True
    assert result.chat_id in world.private.ids["u1"]


@pytest.mark.anyio
async def test_a_chat_started_in_place_of_an_ordinary_one_is_not_marked(world):
    world.chats.add("c1", archived=True)
    world.private.ids["u1"] = ["some-other-chat"]
    result = await post(world, chat_id="c1")
    assert result.created is True
    assert world.private.ids["u1"] == ["some-other-chat"]
    assert [kind for _, kind, _ in world.events] == ["chat:message:incoming"]


@pytest.mark.anyio
async def test_another_users_private_chat_does_not_mark_the_new_one(world):
    world.chats.add("theirs", user_id="u2")
    world.private.ids["u2"] = ["theirs"]
    before = copy.deepcopy(world.chats.rows["theirs"].chat)
    result = await post(world, chat_id="theirs")
    assert result.created is True and world.chats.rows[result.chat_id].user_id == "u1"
    assert world.chats.rows["theirs"].chat == before
    assert "u1" not in world.private.ids


@pytest.mark.anyio
async def test_a_failed_private_lookup_does_not_lose_the_message(world):
    world.chats.add("c1", archived=True)
    world.private.broken = True
    result = await post(world, chat_id="c1")
    assert result.created is True
    assert world.chats.rows[result.chat_id].chat["history"]["currentId"] == result.message_id
    assert [kind for _, kind, _ in world.events] == ["chat:message:incoming"]
