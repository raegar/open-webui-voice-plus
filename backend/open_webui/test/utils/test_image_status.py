"""A failed chat image must say why.

Chat images are generated after the reply has finished, so the failure reason
can no longer be handed to the model to explain; the status line under the reply
is the only place the user can see it.
"""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import open_webui.utils.middleware as mw
from open_webui.utils.middleware import image_failure_status


def test_reason_is_unwrapped_from_the_router_error():
    e = HTTPException(400, detail="[ERROR: The image backend took too long to load, please try again]")

    assert image_failure_status(e) == (
        "Image generation failed: The image backend took too long to load, please try again"
    )


def test_dict_detail_uses_its_message():
    e = HTTPException(400, detail={"message": "bad size", "code": 1})

    assert image_failure_status(e) == "Image generation failed: bad size"


def test_plain_exception_uses_its_text_on_one_line():
    assert image_failure_status(TypeError("x\n  y")) == "Image generation failed: x y"


def test_no_reason_keeps_the_old_fixed_sentence():
    assert image_failure_status(Exception("")) == "An error occurred while generating an image"


def test_long_reason_is_cut():
    status = image_failure_status(Exception("a" * 1000))

    assert len(status) == len("Image generation failed: ") + 300
    assert status.endswith("\u2026")


def _request():
    config = SimpleNamespace(ENABLE_IMAGE_EDIT=False, ENABLE_IMAGE_PROMPT_GENERATION=False)
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(config=config)))


def _chat():
    history = {
        "currentId": "m2",
        "messages": {
            "m1": {"id": "m1", "parentId": None, "role": "user", "content": "a cat on a wall"},
            "m2": {"id": "m2", "parentId": "m1", "role": "assistant", "content": "Here it is."},
        },
    }
    return SimpleNamespace(chat={"history": history})


async def _run_image_handler(monkeypatch, chat, generate):
    events = []

    async def emit(event):
        events.append(event)

    monkeypatch.setattr(mw.Chats, "get_chat_by_id_and_user_id", lambda chat_id, user_id: chat)
    monkeypatch.setattr(mw, "image_generations", generate)

    metadata = {"chat_id": "c1", "message_id": "m2", "features": {"image_generation": True}}
    form_data = {"model": "m", "messages": [{"role": "user", "content": "a cat on a wall"}]}
    await mw.chat_image_generation_handler(
        _request(),
        form_data,
        {"__metadata__": metadata, "__event_emitter__": emit},
        SimpleNamespace(id="u1"),
    )
    return [event["data"] for event in events if event["type"] == "status"]


@pytest.mark.anyio
async def test_handler_shows_the_backend_reason_and_ends_the_status(monkeypatch):
    async def failing(**kwargs):
        raise HTTPException(400, detail="[ERROR: CUDA out of memory]")

    statuses = await _run_image_handler(monkeypatch, _chat(), failing)

    assert statuses[-1] == {
        "description": "Image generation failed: CUDA out of memory",
        "done": True,
        "error": True,
    }


@pytest.mark.anyio
async def test_handler_ends_the_status_when_the_chat_is_gone(monkeypatch):
    async def never(**kwargs):
        raise AssertionError("no image should be requested")

    statuses = await _run_image_handler(monkeypatch, None, never)

    assert statuses == [
        {"description": "Image generation failed: chat not found", "done": True, "error": True}
    ]


@pytest.mark.anyio
async def test_handler_success_is_unchanged(monkeypatch):
    async def ok(**kwargs):
        assert kwargs["form_data"].prompt == "a cat on a wall"
        return [{"url": "/api/v1/files/f1/content"}]

    statuses = await _run_image_handler(monkeypatch, _chat(), ok)

    assert statuses == [
        {"description": "Creating image", "done": False},
        {"description": "Image created", "done": True},
    ]
