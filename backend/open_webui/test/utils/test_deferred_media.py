""""Requesting image/video" must only be announced when generation will follow.

The status is shown as in progress until something finishes it. Generation is
skipped for temporary chats and for native function calling, so announcing it
there left the status shimmering for good.
"""

import inspect
from types import SimpleNamespace

import pytest

import open_webui.utils.middleware as mw
from open_webui.utils.middleware import deferred_media_enabled


def _metadata(**changes):
    metadata = {
        "chat_id": "c1",
        "features": {"image_generation": True, "video_generation": True},
        "params": {},
    }
    metadata.update(changes)
    return metadata


def test_saved_chat_with_the_toggle_on():
    assert deferred_media_enabled(_metadata(), "image") is True
    assert deferred_media_enabled(_metadata(), "video") is True


def test_each_kind_follows_its_own_toggle():
    metadata = _metadata(features={"image_generation": True})

    assert deferred_media_enabled(metadata, "image") is True
    assert deferred_media_enabled(metadata, "video") is False


@pytest.mark.parametrize(
    "changes",
    [
        {"features": {}},
        {"features": None},
        {"chat_id": "local:abc"},
        {"chat_id": None},
        {"chat_id": ""},
        {"params": {"function_calling": "native"}},
    ],
)
def test_off_when_generation_would_not_run(changes):
    assert deferred_media_enabled(_metadata(**changes), "image") is False
    assert deferred_media_enabled(_metadata(**changes), "video") is False


def test_missing_params_do_not_block_generation():
    metadata = _metadata(params=None)
    del metadata["params"]

    assert deferred_media_enabled(metadata, "image") is True


def test_status_and_generation_use_the_same_rule():
    """Two announcements per kind (streamed and not) and one generation each."""
    for kind in ("image", "video"):
        call = f'if deferred_media_enabled(metadata, "{kind}"):'
        assert inspect.getsource(mw.background_tasks_handler).count(call) == 1
        assert inspect.getsource(mw.non_streaming_chat_response_handler).count(call) == 1
        assert inspect.getsource(mw.streaming_chat_response_handler).count(call) == 1


def test_each_generator_gets_its_own_copy_of_the_messages():
    """The image handler adds a system note that must not reach the video prompt."""
    source = inspect.getsource(mw.background_tasks_handler)

    assert source.count('"messages": list(messages)}') == 2


@pytest.mark.anyio
async def test_video_handler_ends_the_status_when_the_chat_is_gone(monkeypatch):
    events = []

    async def emit(event):
        events.append(event["data"])

    monkeypatch.setattr(mw.Chats, "get_chat_by_id_and_user_id", lambda chat_id, user_id: None)

    form_data = {"model": "m", "messages": []}
    result = await mw.chat_video_generation_handler(
        None,
        form_data,
        {"__metadata__": {"chat_id": "c1"}, "__event_emitter__": emit},
        SimpleNamespace(id="u1"),
    )

    assert result is form_data
    assert events == [
        {"description": "Video generation failed: chat not found", "done": True, "error": True}
    ]


@pytest.mark.anyio
async def test_end_media_status_closes_the_status_as_an_error():
    events = []

    async def emitter(event):
        events.append(event)

    await mw.end_media_status(emitter, "Image generation failed")

    assert events == [
        {
            "type": "status",
            "data": {
                "description": "Image generation failed",
                "done": True,
                "error": True,
            },
        }
    ]


@pytest.mark.anyio
async def test_end_media_status_never_raises():
    async def broken(event):
        raise RuntimeError("socket closed")

    await mw.end_media_status(None, "Video generation failed")
    await mw.end_media_status(broken, "Video generation failed")


def test_a_handler_that_fails_outside_its_own_checks_still_ends_the_status():
    source = inspect.getsource(mw.background_tasks_handler)
    for kind in ("image", "video"):
        failed = source.index(f'log.exception("Deferred {kind} generation failed")')
        assert "end_media_status(event_emitter" in source[failed : failed + 200]


# --- The background tasks around the deferred image and video -----------------
#
# "Requesting image/video" is announced before background_tasks_handler runs, and
# only the generation handlers end it. Whatever else goes wrong in there, they
# must still be reached.


def _saved_chat(reply=None):
    reply = {"id": "a1", "parentId": "u1", "role": "assistant", "content": "Hello", "model": "m"} | (
        reply or {}
    )
    return {
        "u1": {"id": "u1", "parentId": None, "role": "user", "content": "Hi"},
        "a1": reply,
    }


def _background(monkeypatch, *, chat=None, title=None, tags=None, follow_ups=None):
    """Run the handler's surroundings on fakes; returns what was called and emitted."""
    seen = {"calls": [], "events": [], "image_messages": None, "video_messages": None}

    async def emit(event):
        seen["events"].append(event)

    def read_chat(chat_id):
        if isinstance(chat, Exception):
            raise chat
        return chat if chat is not None else _saved_chat()

    def task(name, behaviour):
        async def run(request, form_data, user):
            seen["calls"].append(name)
            if isinstance(behaviour, BaseException):
                raise behaviour
            return behaviour

        return run

    async def image(request, form_data, extra_params, user):
        seen["calls"].append("image")
        seen["image_messages"] = form_data["messages"]

    async def video(request, form_data, extra_params, user):
        seen["calls"].append("video")
        seen["video_messages"] = form_data["messages"]

    monkeypatch.setattr(mw.Chats, "get_messages_map_by_chat_id", read_chat)
    monkeypatch.setattr(mw.Chats, "update_chat_title_by_id", lambda *a, **k: None)
    monkeypatch.setattr(mw.Chats, "update_chat_tags_by_id", lambda *a, **k: None)
    monkeypatch.setattr(
        mw.Chats, "upsert_message_to_chat_by_id_and_message_id", lambda *a, **k: None
    )
    monkeypatch.setattr(mw, "schedule_gm_pass", lambda *a, **k: None)
    monkeypatch.setattr(mw, "generate_follow_ups", task("follow-ups", follow_ups))
    monkeypatch.setattr(mw, "generate_title", task("title", title))
    monkeypatch.setattr(mw, "generate_chat_tags", task("tags", tags))
    monkeypatch.setattr(mw, "chat_image_generation_handler", image)
    monkeypatch.setattr(mw, "chat_video_generation_handler", video)

    ctx = {
        "request": None,
        "form_data": {"model": "m", "messages": [{"role": "user", "content": "Hi"}]},
        "user": SimpleNamespace(id="u"),
        "metadata": {**_metadata(), "message_id": "a1"},
        "tasks": {
            mw.TASKS.FOLLOW_UP_GENERATION: True,
            mw.TASKS.TITLE_GENERATION: True,
            mw.TASKS.TAGS_GENERATION: True,
        },
        "event_emitter": emit,
    }
    return ctx, seen


@pytest.mark.anyio
async def test_all_tasks_and_both_generators_run_for_a_normal_reply(monkeypatch):
    ctx, seen = _background(monkeypatch)

    await mw.background_tasks_handler(ctx)

    assert seen["calls"] == ["follow-ups", "title", "tags", "image", "video"]
    assert [m["role"] for m in seen["image_messages"]] == ["user", "assistant"]


@pytest.mark.anyio
@pytest.mark.parametrize("failing", ["follow_ups", "title", "tags"])
async def test_a_task_that_raises_stops_neither_the_others_nor_the_media(monkeypatch, failing):
    ctx, seen = _background(monkeypatch, **{failing: RuntimeError("task model is offline")})

    await mw.background_tasks_handler(ctx)

    assert seen["calls"] == ["follow-ups", "title", "tags", "image", "video"]


@pytest.mark.anyio
async def test_a_saved_reply_without_a_model_still_gets_its_media(monkeypatch):
    chat = _saved_chat()
    del chat["a1"]["model"]
    ctx, seen = _background(monkeypatch, chat=chat)

    await mw.background_tasks_handler(ctx)

    assert seen["calls"] == ["image", "video"]


@pytest.mark.anyio
async def test_a_chat_that_cannot_be_read_still_gets_its_media(monkeypatch):
    ctx, seen = _background(monkeypatch, chat=RuntimeError("database is locked"))

    await mw.background_tasks_handler(ctx)

    assert seen["calls"] == ["image", "video"]
    assert seen["image_messages"] == [{"role": "user", "content": "Hi"}]
    assert seen["image_messages"] is not ctx["form_data"]["messages"]


@pytest.mark.anyio
async def test_a_generator_that_raises_ends_its_status(monkeypatch):
    ctx, seen = _background(monkeypatch)

    async def broken(request, form_data, extra_params, user):
        raise RuntimeError("no image server")

    monkeypatch.setattr(mw, "chat_image_generation_handler", broken)

    await mw.background_tasks_handler(ctx)

    assert seen["calls"][-1] == "video"
    assert [e["data"] for e in seen["events"] if e["type"] == "status"] == [
        {"description": "Image generation failed", "done": True, "error": True}
    ]


@pytest.mark.anyio
async def test_cancelling_the_tasks_is_not_swallowed(monkeypatch):
    import asyncio

    ctx, seen = _background(monkeypatch, title=asyncio.CancelledError())

    with pytest.raises(asyncio.CancelledError):
        await mw.background_tasks_handler(ctx)
