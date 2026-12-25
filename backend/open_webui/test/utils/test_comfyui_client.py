"""How the ComfyUI client behaves when ComfyUI misbehaves.

Every test scripts ComfyUI's side with a fake session, so nothing here opens a
socket. Tests drive their own event loop with asyncio.run, which needs no pytest
plugin.
"""

import asyncio

import pytest
import requests

from open_webui.utils.videos.comfyui import (
    ComfyUIUnavailableError,
    ComfyUIVideoClient,
    ComfyUIVideoError,
)
from open_webui.utils.videos.portrait import generate_portrait


class FakeResponse:
    def __init__(
        self,
        payload=None,
        content=b"",
        content_type="application/json",
        status_code=200,
        text="",
    ):
        self.payload = payload
        self.content = content
        self.headers = {"content-type": content_type}
        self.status_code = status_code
        self.text = text

    def json(self):
        if self.payload is None:
            raise ValueError("not JSON")
        return self.payload


class ScriptedSession:
    """Answers each request from a handler and records what was asked."""

    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return self.handler(method, url, kwargs)

    def paths(self):
        return [(method, url.split("8188", 1)[1]) for method, url, _ in self.calls]


async def no_sleep(_):
    return None


def make_client(handler, **kwargs):
    session = ScriptedSession(handler)
    client = ComfyUIVideoClient(
        "http://comfyui:8188", session=session, poll_interval=0, sleep=no_sleep, **kwargs
    )
    return client, session


def generate(client):
    return asyncio.run(client.generate("prompt", "16:9", 0.2, 3, 7))


MISSING_LORA = {
    "error": {
        "type": "prompt_outputs_failed_validation",
        "message": "Prompt outputs failed validation",
        "details": "Value not in list: lora_name: 'missing_lora.safetensors' not in (list of length 30)",
        "extra_info": {},
    },
    "node_errors": {
        "902": {
            "errors": [
                {
                    "type": "value_not_in_list",
                    "message": "Value not in list",
                    "details": "lora_name: 'missing_lora.safetensors' not in (list of length 30)",
                    "extra_info": {"input_name": "lora_name"},
                }
            ],
            "dependent_outputs": ["92"],
            "class_type": "LoraLoaderModelOnly",
        }
    },
}


def test_a_rejected_workflow_names_the_node_and_the_missing_file():
    def handler(method, url, kwargs):
        assert url.endswith("/prompt")
        return FakeResponse(MISSING_LORA, status_code=400)

    client, _ = make_client(handler)
    with pytest.raises(ComfyUIVideoError) as raised:
        generate(client)
    message = str(raised.value)
    assert message.startswith("ComfyUI rejected the workflow: ")
    assert "LoraLoaderModelOnly" in message
    assert "missing_lora.safetensors" in message
    # The top-level details only repeat the node's own error.
    assert message.count("missing_lora.safetensors") == 1
    assert "400" not in message


def test_a_rejection_without_node_errors_uses_the_top_level_error():
    body = {
        "error": {
            "type": "no_prompt",
            "message": "No prompt provided",
            "details": "No prompt provided",
            "extra_info": {},
        },
        "node_errors": {},
    }
    client, _ = make_client(lambda *a: FakeResponse(body, status_code=400))
    with pytest.raises(ComfyUIVideoError) as raised:
        generate(client)
    assert str(raised.value) == (
        "ComfyUI rejected the workflow: No prompt provided: No prompt provided"
    )


def test_a_rejection_that_is_not_json_falls_back_to_the_status():
    client, _ = make_client(
        lambda *a: FakeResponse(None, status_code=400, text="<html>Bad Request</html>")
    )
    with pytest.raises(ComfyUIVideoError) as raised:
        generate(client)
    assert str(raised.value) == "ComfyUI rejected the workflow (HTTP 400)"


def test_a_long_rejection_is_cut_to_a_readable_length():
    body = {
        "node_errors": {
            str(index): {
                "errors": [{"message": "Value not in list", "details": "x" * 500}],
                "class_type": "LoraLoaderModelOnly",
            }
            for index in range(10)
        }
    }
    client, _ = make_client(lambda *a: FakeResponse(body, status_code=400))
    with pytest.raises(ComfyUIVideoError) as raised:
        generate(client)
    assert len(str(raised.value)) <= len("ComfyUI rejected the workflow: ") + 400


def test_an_accepted_prompt_without_an_id_is_still_an_error():
    client, _ = make_client(lambda *a: FakeResponse({"number": 3}))
    with pytest.raises(ComfyUIVideoError, match="ComfyUI rejected the workflow"):
        generate(client)


@pytest.mark.parametrize(
    "failure",
    [
        requests.ConnectionError("[Errno 101] Network is unreachable"),
        requests.ConnectTimeout("connect timed out"),
        requests.ReadTimeout("read timed out"),
    ],
)
def test_an_unreachable_comfyui_is_reported_in_plain_words(failure):
    def handler(method, url, kwargs):
        raise failure

    client, _ = make_client(handler, api_key="not-for-display")
    with pytest.raises(ComfyUIUnavailableError) as raised:
        generate(client)
    assert str(raised.value) == (
        "ComfyUI is not answering at http://comfyui:8188. Check that it is running."
    )
    # Callers that catch the client's own error type keep working.
    assert isinstance(raised.value, ComfyUIVideoError)


def test_a_refused_upload_names_the_file_and_the_status():
    client, _ = make_client(lambda *a: FakeResponse(None, status_code=400))
    with pytest.raises(ComfyUIVideoError) as raised:
        asyncio.run(client.upload_image(b"bytes", "first-frame.png", "image/png"))
    assert str(raised.value) == "ComfyUI refused the upload of first-frame.png (HTTP 400)"


def test_requests_default_to_a_30_second_timeout_and_carry_the_api_key():
    client, session = make_client(
        lambda *a: FakeResponse({"prompt_id": "p"}), api_key="secret-key"
    )
    assert asyncio.run(client.queue_prompt({"1": {}})) == "p"
    _, _, kwargs = session.calls[0]
    assert kwargs["timeout"] == 30
    assert kwargs["headers"] == {"Authorization": "Bearer secret-key"}
    assert kwargs["json"]["prompt"] == {"1": {}}


def test_a_rejected_portrait_workflow_reads_the_same_and_still_frees_memory():
    def handler(method, url, kwargs):
        if url.endswith("/free"):
            return FakeResponse({})
        if url.endswith("/prompt"):
            return FakeResponse(MISSING_LORA, status_code=400)
        raise AssertionError(url)

    client, session = make_client(handler)
    with pytest.raises(ComfyUIVideoError) as raised:
        asyncio.run(generate_portrait(client, "a portrait", 1))
    assert "LoraLoaderModelOnly" in str(raised.value)
    assert "missing_lora.safetensors" in str(raised.value)
    # Memory is cleared before the portrait and again after it, even when it fails.
    assert session.paths() == [("POST", "/free"), ("POST", "/prompt"), ("POST", "/free")]


def test_a_portrait_survives_a_comfyui_that_cannot_free_its_memory():
    """Freeing memory is best effort: neither an error status nor an outage on
    /free may stop the portrait itself."""
    history = {
        "p": {
            "outputs": {"9": {"images": [{"filename": "portrait.png", "subfolder": ""}]}},
            "status": {"completed": True, "status_str": "success"},
        }
    }
    free_calls = []

    def handler(method, url, kwargs):
        if url.endswith("/free"):
            free_calls.append(True)
            if len(free_calls) == 1:
                return FakeResponse(None, status_code=500)
            raise requests.ConnectionError("gone")
        if url.endswith("/prompt"):
            return FakeResponse({"prompt_id": "p"})
        if "/history/" in url:
            return FakeResponse(history)
        if "/view?" in url:
            return FakeResponse(content=b"png", content_type="image/png")
        raise AssertionError(url)

    client, _ = make_client(handler)
    data, filename, content_type = asyncio.run(generate_portrait(client, "a portrait", 1))
    assert (data, filename, content_type) == (b"png", "portrait.png", "image/png")
    assert len(free_calls) == 2


def queued_then(history_entry):
    """A ComfyUI that accepts the prompt and answers every progress check the same."""

    def handler(method, url, kwargs):
        if url.endswith("/prompt"):
            return FakeResponse({"prompt_id": "p"})
        if "/history/" in url:
            return FakeResponse({"p": history_entry} if history_entry is not None else {})
        raise AssertionError(url)

    return handler


def test_a_node_that_fails_reports_comfyuis_own_message():
    entry = {
        "outputs": {},
        "status": {
            "status_str": "error",
            "completed": False,
            "messages": [
                ["execution_start", {"prompt_id": "p"}],
                [
                    "execution_error",
                    {
                        "node_type": "VAEDecode",
                        "exception_message": "Allocation on device would exceed allowed memory.",
                    },
                ],
            ],
        },
    }
    client, session = make_client(queued_then(entry))
    with pytest.raises(ComfyUIVideoError) as raised:
        generate(client)
    assert str(raised.value) == "Allocation on device would exceed allowed memory."
    # It failed on the first check, and nothing was downloaded.
    assert [path for _, path in session.paths()] == ["/prompt", "/history/p"]


def test_a_failed_node_without_a_message_names_the_node():
    entry = {
        "outputs": {},
        "status": {"messages": [["execution_error", {"node_type": "SaveVideo"}]]},
    }
    client, _ = make_client(queued_then(entry))
    with pytest.raises(ComfyUIVideoError, match="^SaveVideo$"):
        generate(client)


def test_a_render_that_outlasts_the_timeout_says_so():
    client, _ = make_client(queued_then(None), timeout=0)
    with pytest.raises(ComfyUIVideoError) as raised:
        generate(client)
    assert "did not finish within 0 seconds" in str(raised.value)


def finished(filename, declared_type):
    """A ComfyUI whose render is already done, serving it with the given type."""
    entry = {
        "outputs": {"9": {"images": [{"filename": filename, "subfolder": "", "type": "output"}]}},
        "status": {"completed": True, "status_str": "success"},
    }

    def handler(method, url, kwargs):
        if url.endswith("/free"):
            return FakeResponse({})
        if url.endswith("/prompt"):
            return FakeResponse({"prompt_id": "p"})
        if "/history/" in url:
            return FakeResponse({"p": entry})
        if "/view?" in url:
            return FakeResponse(content=b"bytes", content_type=declared_type)
        raise AssertionError(url)

    return handler


@pytest.mark.parametrize(
    "filename, declared_type, stored_type",
    [
        ("clip.mp4", "video/mp4", "video/mp4"),
        ("clip.mp4", "video/mp4; charset=binary", "video/mp4"),
        ("clip.mp4", "Video/MP4", "video/mp4"),
        # ComfyUI falls back to this when its host has no association for the file.
        ("clip.mp4", "application/octet-stream", "video/mp4"),
        ("clip.webm", "application/octet-stream", "video/webm"),
        ("clip.mov", "", "video/quicktime"),
        ("clip.mkv", None, "video/x-matroska"),
        # What it declares wins when it is a video type at all.
        ("clip.mp4", "video/webm", "video/webm"),
    ],
)
def test_a_downloaded_clip_is_always_stored_as_a_video(filename, declared_type, stored_type):
    """History lists only files whose type starts with video/, so a clip stored
    under anything else would never be seen again."""
    client, _ = make_client(finished(filename, declared_type))
    assert generate(client) == (b"bytes", filename, stored_type)


@pytest.mark.parametrize(
    "filename, declared_type, stored_type",
    [
        ("portrait.png", "image/png", "image/png"),
        ("portrait.png", "application/octet-stream", "image/png"),
        ("portrait.jpg", "", "image/jpeg"),
        ("portrait.webp", "binary/octet-stream", "image/webp"),
    ],
)
def test_a_downloaded_portrait_is_always_stored_as_a_picture(filename, declared_type, stored_type):
    client, _ = make_client(finished(filename, declared_type))
    result = asyncio.run(generate_portrait(client, "a portrait", 1))
    assert result == (b"bytes", filename, stored_type)
