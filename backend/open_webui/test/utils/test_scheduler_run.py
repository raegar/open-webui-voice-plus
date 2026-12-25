"""A scheduled run from start to finish, with the database and the model call faked.

The fake model call first does what the real app does to the saved chat (it
upserts a few fields under the reply's id and makes that the current message),
then answers, fails or throws.
"""

import asyncio
import copy
import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.responses import JSONResponse

from open_webui.utils import scheduler


class FakeChats:
    def __init__(self, chat):
        self.rows = {
            "c1": SimpleNamespace(id="c1", user_id="u1", title="Morning", chat=chat)
        }
        self.saves = 0

    def get_chat_by_id_and_user_id(self, id, user_id):
        row = self.rows.get(id)
        if row is None or row.user_id != user_id:
            return None
        # Like the database, every read hands out its own copy.
        return SimpleNamespace(
            id=row.id, user_id=row.user_id, title=row.title, chat=copy.deepcopy(row.chat)
        )

    def update_chat_by_id(self, id, chat):
        self.rows[id].chat = copy.deepcopy(chat)
        self.saves += 1
        return self.rows[id]

    def upstream_upsert(self, message_id, fields):
        """What the app's own upsert does: merge or create, then make it current."""
        history = self.rows["c1"].chat["history"]
        history["messages"][message_id] = {**history["messages"].get(message_id, {}), **fields}
        history["currentId"] = message_id


def healthy_chat():
    return {
        "title": "Morning",
        "history": {
            "currentId": "a1",
            "messages": {
                "u1": {
                    "id": "u1", "parentId": None, "childrenIds": ["a1"], "role": "user",
                    "content": "Hello", "timestamp": 100,
                },
                "a1": {
                    "id": "a1", "parentId": "u1", "childrenIds": [], "role": "assistant",
                    "content": "Hi Alex", "timestamp": 101, "done": True,
                },
            },
        },
    }


@pytest.fixture
def world(monkeypatch):
    chats = FakeChats(healthy_chat())
    mirrored, last_runs = [], []
    monkeypatch.setattr(scheduler, "Chats", chats)
    monkeypatch.setattr(
        scheduler, "Users", SimpleNamespace(get_user_by_id=lambda id: SimpleNamespace(id=id))
    )
    monkeypatch.setattr(
        scheduler, "ScheduledJobs", SimpleNamespace(set_last_run=last_runs.append)
    )
    monkeypatch.setattr(
        scheduler,
        "ChatMessages",
        SimpleNamespace(upsert_message=lambda **kw: mirrored.append(kw)),
    )

    async def never_busy(redis, chat_id):
        return False

    monkeypatch.setattr(scheduler, "has_active_tasks", never_busy)

    announced = []

    async def announce(job, chat_title, message_id, text):
        # Record what was already saved when the pages were told.
        saved = copy.deepcopy(chats.rows[job.chat_id].chat["history"]["messages"].get(message_id))
        announced.append(SimpleNamespace(title=chat_title, message_id=message_id, text=text, saved=saved))

    monkeypatch.setattr(scheduler, "_announce", announce)
    # Module state must not leak from one test's event loop into the next.
    monkeypatch.setattr(scheduler, "_chat_locks", {})
    monkeypatch.setattr(scheduler, "_running", set())
    monkeypatch.setattr(scheduler, "_tasks", set())
    app = SimpleNamespace(
        state=SimpleNamespace(MODELS={"mock-echo": {"name": "Mock"}}, redis=None)
    )
    job = SimpleNamespace(
        id="j1", user_id="u1", chat_id="c1", model_id="mock-echo",
        prompt="Good morning", title="Morning",
    )
    return SimpleNamespace(
        chats=chats, mirrored=mirrored, last_runs=last_runs, app=app, job=job, calls=[],
        announced=announced,
    )


def model_call(world, monkeypatch, outcome, stub=("model",)):
    """Install a fake model call that writes upstream's stub, then does `outcome`."""

    async def fake(request, form_data, user):
        world.calls.append(copy.deepcopy(form_data))
        fields = {"parentId": form_data["parent_id"]}
        if "model" in stub:
            fields["model"] = form_data["model"]
        if "error" in stub:
            fields["error"] = {"content": "connection refused"}
        if stub:
            world.chats.upstream_upsert(form_data["id"], fields)
        if isinstance(outcome, Exception):
            raise outcome
        if asyncio.iscoroutinefunction(outcome):
            return await outcome(form_data)
        return outcome

    monkeypatch.setattr(scheduler, "_complete", fake)


def answer(text="Good morning Alex"):
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


def assert_sound(chat):
    messages = chat["history"]["messages"]
    for message_id, message in messages.items():
        assert message["id"] == message_id
        assert message["role"] in ("user", "assistant")
        assert isinstance(message["childrenIds"], list)
        if message["parentId"] is not None:
            assert message_id in messages[message["parentId"]]["childrenIds"]
        for child_id in message["childrenIds"]:
            assert messages[child_id]["parentId"] == message_id


def exchange(world):
    """The prompt and reply of the latest run, checked for shape."""
    chat = world.chats.rows["c1"].chat
    assert_sound(chat)
    messages = chat["history"]["messages"]
    reply = messages[chat["history"]["currentId"]]
    prompt = messages[reply["parentId"]]
    assert reply["role"] == "assistant" and reply["done"] is True
    assert prompt["role"] == "user" and prompt["content"] == "Good morning"
    assert [m["id"] for m in chat["messages"]][-2:] == [prompt["id"], reply["id"]]
    return prompt, reply


@pytest.mark.anyio
async def test_a_run_adds_a_linked_prompt_and_reply(world, monkeypatch):
    model_call(world, monkeypatch, answer())
    await scheduler.run_scheduled_job(world.app, world.job)

    prompt, reply = exchange(world)
    chat = world.chats.rows["c1"].chat
    assert prompt["parentId"] == "a1"
    assert chat["history"]["messages"]["a1"]["childrenIds"] == [prompt["id"]]
    assert reply["content"] == "Good morning Alex" and "error" not in reply
    assert reply["model"] == "mock-echo" and reply["modelName"] == "Mock"
    assert world.chats.rows["c1"].title == "Morning"
    assert world.last_runs == ["j1"]
    # The chat_message table gets both messages, and the reply in its final state.
    assert {m["message_id"] for m in world.mirrored} == {prompt["id"], reply["id"]}
    assert world.mirrored[-1]["data"]["content"] == "Good morning Alex"

    sent = world.calls[0]
    assert sent["messages"] == [
        {"role": "user", "content": "Hello"},
        {"role": "assistant", "content": "Hi Alex"},
        {"role": "user", "content": "Good morning"},
    ]
    assert sent["id"] == reply["id"] and sent["parent_id"] == prompt["id"]
    assert sent["chat_id"] == "c1" and sent["stream"] is False and "session_id" not in sent


@pytest.mark.anyio
async def test_the_reply_is_saved_whole_before_the_model_is_called(world, monkeypatch):
    seen = {}

    async def look(form_data):
        chat = world.chats.rows["c1"].chat
        seen["reply"] = copy.deepcopy(chat["history"]["messages"][form_data["id"]])
        assert_sound(chat)
        return answer()

    model_call(world, monkeypatch, look)
    await scheduler.run_scheduled_job(world.app, world.job)
    assert seen["reply"]["role"] == "assistant" and seen["reply"]["done"] is False


@pytest.mark.anyio
async def test_a_call_that_throws_inside_the_app_leaves_a_whole_errored_reply(world, monkeypatch):
    # The app swallows the exception, stores the error text and returns nothing.
    model_call(world, monkeypatch, None, stub=("error",))
    await scheduler.run_scheduled_job(world.app, world.job)
    _, reply = exchange(world)
    assert reply["content"] == "" and reply["error"] == {"content": "connection refused"}


@pytest.mark.anyio
async def test_a_provider_error_status_is_shown_on_the_reply(world, monkeypatch):
    response = JSONResponse(status_code=500, content={"error": {"message": "mock failure"}})
    model_call(world, monkeypatch, response)
    await scheduler.run_scheduled_job(world.app, world.job)
    _, reply = exchange(world)
    assert reply["content"] == "" and reply["error"] == {"content": "mock failure"}


@pytest.mark.anyio
async def test_a_refused_request_is_shown_on_the_reply(world, monkeypatch):
    model_call(world, monkeypatch, HTTPException(status_code=400, detail="Model not found"), stub=())
    await scheduler.run_scheduled_job(world.app, world.job)
    _, reply = exchange(world)
    assert reply["error"] == {"content": "Model not found"}
    assert world.last_runs == ["j1"]


@pytest.mark.anyio
async def test_an_unexpected_exception_is_shown_without_its_text(world, monkeypatch):
    model_call(world, monkeypatch, RuntimeError("secret detail"), stub=())
    await scheduler.run_scheduled_job(world.app, world.job)
    _, reply = exchange(world)
    assert reply["error"] == {"content": "The run failed: RuntimeError"}


@pytest.mark.anyio
async def test_an_answer_with_no_text_counts_as_no_reply(world, monkeypatch):
    model_call(world, monkeypatch, answer("  "))
    await scheduler.run_scheduled_job(world.app, world.job)
    _, reply = exchange(world)
    assert reply["error"] == {"content": "The model did not reply"}


@pytest.mark.anyio
async def test_a_hung_call_is_given_up_on(world, monkeypatch):
    async def hang(form_data):
        await asyncio.sleep(30)

    monkeypatch.setattr(scheduler, "RUN_TIMEOUT_SECONDS", 0.01)
    model_call(world, monkeypatch, hang)
    await scheduler.run_scheduled_job(world.app, world.job)
    _, reply = exchange(world)
    assert reply["error"]["content"].startswith("Timed out")


@pytest.mark.anyio
async def test_the_run_after_a_failed_one_starts_beside_it(world, monkeypatch):
    model_call(world, monkeypatch, None, stub=("error",))
    await scheduler.run_scheduled_job(world.app, world.job)
    failed_prompt, failed_reply = exchange(world)

    model_call(world, monkeypatch, answer())
    await scheduler.run_scheduled_job(world.app, world.job)
    prompt, reply = exchange(world)
    chat = world.chats.rows["c1"].chat
    assert prompt["parentId"] == "a1"
    assert chat["history"]["messages"]["a1"]["childrenIds"] == [failed_prompt["id"], prompt["id"]]
    assert reply["content"] == "Good morning Alex"
    # The model is not sent the unanswered prompt or its empty reply.
    assert [m["content"] for m in world.calls[-1]["messages"]] == ["Hello", "Hi Alex", "Good morning"]
    # The failed exchange is still there, on its own branch.
    assert chat["history"]["messages"][failed_reply["id"]]["error"]


@pytest.mark.anyio
async def test_a_chat_damaged_by_the_old_scheduler_gets_a_sound_new_exchange(world, monkeypatch):
    messages = world.chats.rows["c1"].chat["history"]["messages"]
    # Old runs: a prompt saved without the child link, and after a failure a
    # stub with no id or role left as the current message.
    messages["old-prompt"] = {
        "id": "old-prompt", "parentId": "a1", "childrenIds": [], "role": "user",
        "content": "Good morning", "timestamp": 200,
    }
    messages["old-reply"] = {
        "id": "old-reply", "parentId": "old-prompt", "childrenIds": [], "role": "assistant",
        "content": "Morning!", "timestamp": 201, "done": True,
    }
    messages["bad-prompt"] = {
        "id": "bad-prompt", "parentId": "old-reply", "childrenIds": [], "role": "user",
        "content": "Good morning", "timestamp": 300,
    }
    messages["stub"] = {"parentId": "bad-prompt", "error": {"content": "boom"}}
    world.chats.rows["c1"].chat["history"]["currentId"] = "stub"
    before = copy.deepcopy(messages)

    model_call(world, monkeypatch, answer())
    await scheduler.run_scheduled_job(world.app, world.job)

    chat = world.chats.rows["c1"].chat
    messages = chat["history"]["messages"]
    reply = messages[chat["history"]["currentId"]]
    prompt = messages[reply["parentId"]]
    assert reply["content"] == "Good morning Alex" and prompt["parentId"] == "old-reply"
    # The old run's missing links are repaired on the branch in use.
    assert messages["a1"]["childrenIds"] == ["old-prompt"]
    assert messages["old-prompt"]["childrenIds"] == ["old-reply"]
    assert messages["old-reply"]["childrenIds"] == [prompt["id"]]
    assert [m["id"] for m in chat["messages"]] == [
        "u1", "a1", "old-prompt", "old-reply", prompt["id"], reply["id"],
    ]
    # Nothing that was there is lost or rewritten beyond the added links.
    assert messages["stub"] == before["stub"] and messages["bad-prompt"] == before["bad-prompt"]
    assert messages["u1"] == before["u1"]
    assert messages["old-reply"]["content"] == "Morning!"


@pytest.mark.anyio
async def test_a_page_save_during_the_run_does_not_orphan_the_reply(world, monkeypatch):
    async def page_saves_its_copy(form_data):
        # A page that still held the chat from before the run saves it, with one
        # more exchange the user typed there.
        chat = healthy_chat()
        messages = chat["history"]["messages"]
        messages["a1"]["childrenIds"] = ["u2"]
        messages["u2"] = {
            "id": "u2", "parentId": "a1", "childrenIds": ["a2"], "role": "user",
            "content": "One more thing", "timestamp": 400,
        }
        messages["a2"] = {
            "id": "a2", "parentId": "u2", "childrenIds": [], "role": "assistant",
            "content": "Sure", "timestamp": 401, "done": True,
        }
        chat["history"]["currentId"] = "a2"
        world.chats.rows["c1"].chat = chat
        # The app then upserts its stub under the reply id, which is no longer there.
        world.chats.upstream_upsert(
            form_data["id"], {"parentId": form_data["parent_id"], "model": form_data["model"]}
        )
        return answer()

    model_call(world, monkeypatch, page_saves_its_copy, stub=())
    await scheduler.run_scheduled_job(world.app, world.job)

    prompt, reply = exchange(world)
    chat = world.chats.rows["c1"].chat
    assert [m["id"] for m in chat["messages"]] == ["u1", "a1", "u2", "a2", prompt["id"], reply["id"]]
    assert reply["content"] == "Good morning Alex"


@pytest.mark.anyio
async def test_a_run_waits_for_a_reply_being_written_in_the_chat(world, monkeypatch):
    answers = iter([True, True, False, False])

    async def busy_twice(redis, chat_id):
        return next(answers, False)

    monkeypatch.setattr(scheduler, "has_active_tasks", busy_twice)
    monkeypatch.setattr(scheduler, "BUSY_POLL_SECONDS", 0)
    model_call(world, monkeypatch, answer())
    await scheduler.run_scheduled_job(world.app, world.job)
    exchange(world)


@pytest.mark.anyio
async def test_a_chat_that_stays_busy_is_left_untouched(world, monkeypatch):
    async def always_busy(redis, chat_id):
        return True

    monkeypatch.setattr(scheduler, "has_active_tasks", always_busy)
    monkeypatch.setattr(scheduler, "BUSY_WAIT_SECONDS", 0)
    model_call(world, monkeypatch, answer())
    await scheduler.run_scheduled_job(world.app, world.job)
    assert world.chats.rows["c1"].chat == healthy_chat()
    assert world.calls == [] and world.chats.saves == 0


@pytest.mark.anyio
async def test_a_missing_chat_or_user_writes_nothing(world, monkeypatch):
    model_call(world, monkeypatch, answer())
    world.job.chat_id = "nope"
    await scheduler.run_scheduled_job(world.app, world.job)
    world.job.chat_id, world.job.user_id = "c1", "someone-else"
    await scheduler.run_scheduled_job(world.app, world.job)
    assert world.calls == [] and world.chats.saves == 0
    assert world.last_runs == ["j1", "j1"]


@pytest.mark.anyio
async def test_a_chat_with_only_the_old_flat_list_is_left_untouched(world, monkeypatch):
    legacy = {"title": "Old", "messages": [{"role": "user", "content": "Hi"}]}
    world.chats.rows["c1"].chat = copy.deepcopy(legacy)
    model_call(world, monkeypatch, answer())
    await scheduler.run_scheduled_job(world.app, world.job)
    assert world.chats.rows["c1"].chat == legacy and world.calls == []


@pytest.mark.anyio
async def test_an_empty_chat_gets_the_exchange_as_its_first_messages(world, monkeypatch):
    world.chats.rows["c1"].chat = {"history": {"messages": {}, "currentId": None}}
    model_call(world, monkeypatch, answer())
    await scheduler.run_scheduled_job(world.app, world.job)
    prompt, _ = exchange(world)
    assert prompt["parentId"] is None
    # The row's title is not reset by a chat body that has none.
    assert world.chats.rows["c1"].chat["title"] == "Morning"


@pytest.mark.anyio
async def test_open_pages_are_told_once_after_the_reply_is_saved(world, monkeypatch):
    model_call(world, monkeypatch, answer())
    await scheduler.run_scheduled_job(world.app, world.job)
    _, reply = exchange(world)
    assert len(world.announced) == 1
    told = world.announced[0]
    assert told.message_id == reply["id"] and told.title == "Morning"
    assert told.text == "Good morning Alex"
    assert told.saved["content"] == "Good morning Alex" and told.saved["done"] is True


@pytest.mark.anyio
async def test_open_pages_are_told_why_a_run_failed(world, monkeypatch):
    response = JSONResponse(status_code=500, content={"error": {"message": "mock failure"}})
    model_call(world, monkeypatch, response)
    await scheduler.run_scheduled_job(world.app, world.job)
    assert [told.text for told in world.announced] == ["Morning: mock failure"]
    assert world.announced[0].saved["done"] is True


@pytest.mark.anyio
async def test_nothing_is_announced_when_nothing_was_written(world, monkeypatch):
    model_call(world, monkeypatch, answer())
    world.job.chat_id = "nope"
    await scheduler.run_scheduled_job(world.app, world.job)
    assert world.announced == []


@pytest.mark.anyio
async def test_a_socket_failure_does_not_fail_the_run(world, monkeypatch):
    monkeypatch.undo()  # put the real _announce back, then rebuild the rest by hand
    chats = FakeChats(healthy_chat())
    monkeypatch.setattr(scheduler, "Chats", chats)
    monkeypatch.setattr(
        scheduler, "Users", SimpleNamespace(get_user_by_id=lambda id: SimpleNamespace(id=id))
    )
    monkeypatch.setattr(scheduler, "ScheduledJobs", SimpleNamespace(set_last_run=lambda id: None))
    monkeypatch.setattr(scheduler, "ChatMessages", SimpleNamespace(upsert_message=lambda **kw: None))

    async def never_busy(redis, chat_id):
        return False

    monkeypatch.setattr(scheduler, "has_active_tasks", never_busy)

    def broken_emitter(*args, **kwargs):
        raise RuntimeError("socket down")

    monkeypatch.setattr(scheduler, "get_event_emitter", broken_emitter)
    world.chats = chats
    model_call(world, monkeypatch, answer())
    await scheduler.run_scheduled_job(world.app, world.job)
    _, reply = exchange(world)
    assert reply["content"] == "Good morning Alex"


@pytest.mark.anyio
async def test_the_announcement_is_an_incoming_message_event_with_a_preview(monkeypatch):
    sent = []

    def emitter(request_info, update_db=True):
        async def emit(event):
            sent.append((request_info, update_db, event))

        return emit

    monkeypatch.setattr(scheduler, "get_event_emitter", emitter)
    job = SimpleNamespace(id="j1", user_id="u1", chat_id="c1")
    await scheduler._announce(job, "Morning", "m1", "x" * 5000)
    info, update_db, event = sent[0]
    assert info == {"user_id": "u1", "chat_id": "c1", "message_id": "m1"} and update_db is False
    assert event["type"] == "chat:message:incoming"
    assert event["data"]["done"] is True and event["data"]["title"] == "Morning"
    assert len(event["data"]["content"]) == scheduler.ANNOUNCE_PREVIEW_CHARS


@pytest.mark.anyio
async def test_a_job_is_not_started_twice_at_once(world, monkeypatch):
    release = asyncio.Event()

    async def wait_for_release(form_data):
        await release.wait()
        return answer()

    model_call(world, monkeypatch, wait_for_release)
    assert scheduler.start_job(world.app, world.job) is True
    assert scheduler.start_job(world.app, world.job) is False
    await asyncio.sleep(0.01)
    assert scheduler.start_job(world.app, world.job) is False

    release.set()
    await asyncio.gather(*scheduler._tasks)
    await asyncio.sleep(0)  # let the done callbacks run
    assert not scheduler._running and not scheduler._tasks
    assert len(world.calls) == 1
    exchange(world)

    assert scheduler.start_job(world.app, world.job) is True
    await asyncio.gather(*scheduler._tasks)
    assert len(world.calls) == 2


@pytest.mark.anyio
async def test_two_jobs_for_one_chat_run_one_after_the_other(world, monkeypatch):
    release = asyncio.Event()

    async def wait_for_release(form_data):
        await release.wait()
        return answer(f"Reply to: {form_data['messages'][-1]['content']}")

    model_call(world, monkeypatch, wait_for_release)
    second = SimpleNamespace(**{**vars(world.job), "id": "j2", "prompt": "And the weather?"})
    assert scheduler.start_job(world.app, world.job) is True
    assert scheduler.start_job(world.app, second) is True
    await asyncio.sleep(0.01)
    assert len(world.calls) == 1  # the second waits for the first to finish

    release.set()
    await asyncio.gather(*scheduler._tasks)
    chat = world.chats.rows["c1"].chat
    assert_sound(chat)
    assert [m["content"] for m in chat["messages"]] == [
        "Hello", "Hi Alex",
        "Good morning", "Reply to: Good morning",
        "And the weather?", "Reply to: And the weather?",
    ]
    # The second run's model call saw the first run's exchange.
    assert [m["content"] for m in world.calls[1]["messages"]][-3:] == [
        "Good morning", "Reply to: Good morning", "And the weather?",
    ]


@pytest.mark.anyio
async def test_read_completion_shapes():
    read = scheduler.read_completion
    assert await read(None) == (None, None)
    assert await read(answer("Hi")) == ("Hi", None)
    assert await read({"choices": []}) == (None, None)
    assert await read({"error": "plain"}) == (None, "plain")
    assert await read({"detail": "not allowed"}) == (None, "not allowed")
    assert await read(JSONResponse(content=answer("Hi"))) == ("Hi", None)
    assert await read(SimpleNamespace(body=b"not json")) == (None, None)
    assert await read(SimpleNamespace(body=json.dumps([1]).encode())) == (None, None)
    long = await read({"error": {"message": "x" * 2000}})
    assert len(long[1]) == 500


def test_the_log_never_carries_the_reply_or_the_job_title():
    import inspect
    import re

    source = inspect.getsource(scheduler)
    log_calls = re.findall(r"log\.\w+\((?:[^()]|\([^()]*\))*\)", source, re.S)
    assert len(log_calls) > 5
    for call in log_calls:
        assert "job.title" not in call and "job.prompt" not in call and "response" not in call, call
