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
