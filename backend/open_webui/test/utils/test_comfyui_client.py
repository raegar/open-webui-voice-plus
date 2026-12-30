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


def route(url):
    """The route a request asked for, with the /api prefix every request must carry."""
    path = url.split("8188", 1)[1]
    assert path.startswith("/api/"), f"{path} was requested without the /api prefix"
    return path[len("/api") :]


class ScriptedSession:
    """Answers each request from a handler and records what was asked."""

    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return self.handler(method, url, kwargs)

    def paths(self):
        return [(method, route(url)) for method, url, _ in self.calls]


async def no_sleep(_):
    return None


def test_a_base_url_that_already_ends_in_api_is_not_given_the_prefix_twice():
    assert ComfyUIVideoClient("http://comfyui:8188").api_url == "http://comfyui:8188/api"
    assert ComfyUIVideoClient("http://comfyui:8188/").api_url == "http://comfyui:8188/api"
    assert ComfyUIVideoClient("http://comfyui:8188/api").api_url == "http://comfyui:8188/api"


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


# --- waiting for a render ---------------------------------------------------

VIDEO_DONE = {
    "outputs": {"92": {"images": [{"filename": "clip.mp4", "subfolder": "video", "type": "output"}]}},
    "status": {"completed": True, "status_str": "success"},
}
PORTRAIT_DONE = {
    "outputs": {"9": {"images": [{"filename": "portrait.png", "subfolder": ""}]}},
    "status": {"completed": True, "status_str": "success"},
}


class Comfy:
    """A scripted ComfyUI. `history` is a list of answers to successive progress
    checks, the last one repeating: a history entry, None for "no record of this
    prompt", or an exception to raise. `queue` works the same for /queue, with
    "pending", "running", None for an empty queue, or an exception."""

    def __init__(self, history, queue=(None,), view=None):
        self.history = list(history)
        self.queue = list(queue)
        self.view = list(view or [FakeResponse(content=b"bytes", content_type="video/mp4")])
        self.counts = {"history": 0, "queue": 0, "view": 0, "free": 0}
        self.posted = []

    def _next(self, name, script):
        index = min(self.counts[name], len(script) - 1)
        self.counts[name] += 1
        answer = script[index]
        if isinstance(answer, Exception):
            raise answer
        return answer

    def __call__(self, method, url, kwargs):
        if method == "POST":
            self.posted.append((route(url), kwargs.get("json")))
            if url.endswith("/queue") or url.endswith("/interrupt"):
                # ComfyUI answers both with an empty 200.
                return FakeResponse(None)
        if url.endswith("/free"):
            self.counts["free"] += 1
            return FakeResponse({})
        if url.endswith("/prompt"):
            return FakeResponse({"prompt_id": "p"})
        if "/history/" in url:
            answer = self._next("history", self.history)
            if isinstance(answer, FakeResponse):
                return answer
            return FakeResponse({"p": answer} if answer is not None else {})
        if url.endswith("/queue") and method == "GET":
            answer = self._next("queue", self.queue)
            if isinstance(answer, FakeResponse):
                return answer
            item = [0, "p", {}, {}, []]
            other = [1, "someone-elses-prompt", {}, {}, []]
            return FakeResponse(
                {
                    "queue_running": [item] if answer == "running" else [other],
                    "queue_pending": [item] if answer == "pending" else [],
                }
            )
        if "/view?" in url:
            return self._next("view", self.view)
        raise AssertionError(f"{method} {url}")


def render(comfy, **kwargs):
    client, _ = make_client(comfy, **kwargs)
    return generate(client)


def failure(comfy, **kwargs):
    with pytest.raises(ComfyUIVideoError) as raised:
        render(comfy, **kwargs)
    return str(raised.value)


def test_a_render_stopped_in_comfyui_fails_at_once():
    """Cancelling in ComfyUI's own window leaves an entry with no error message and
    no output. That used to be waited on until the timeout, with the queue held."""
    interrupted = {
        "outputs": {},
        "status": {
            "status_str": "error",
            "completed": False,
            "messages": [
                ["execution_start", {"prompt_id": "p"}],
                ["execution_interrupted", {"prompt_id": "p", "node_type": "SamplerCustomAdvanced"}],
            ],
        },
    }
    comfy = Comfy([interrupted])
    assert failure(comfy) == "The render was interrupted in ComfyUI"
    assert comfy.counts["history"] == 1


def test_a_node_error_is_reported_ahead_of_an_interruption():
    entry = {
        "status": {
            "status_str": "error",
            "messages": [
                ["execution_interrupted", {}],
                ["execution_error", {"exception_message": "  out of\nmemory  "}],
            ],
        }
    }
    assert failure(Comfy([entry])) == "out of memory"


@pytest.mark.parametrize(
    "status",
    [
        {"status_str": "error", "completed": False, "messages": []},
        {"status_str": "error", "completed": False},
        {"status_str": "error", "completed": True, "messages": None},
    ],
)
def test_an_unexplained_error_status_fails_at_once(status):
    comfy = Comfy([{"outputs": {}, "status": status}])
    assert failure(comfy) == "ComfyUI execution finished with status error"
    assert comfy.counts["history"] == 1


def test_a_successful_run_that_saved_nothing_fails_at_once():
    comfy = Comfy([{"outputs": {}, "status": {"status_str": "success", "completed": True}}])
    assert failure(comfy) == "ComfyUI finished without producing a video"
    assert comfy.counts["history"] == 1


@pytest.mark.parametrize(
    "entry",
    [
        {"outputs": {}, "status": {}},
        {"outputs": {}, "status": None},
        {"outputs": {}},
        {"outputs": {"92": {"images": []}}, "status": {"messages": [["execution_start", {}]]}},
    ],
)
def test_an_entry_that_says_nothing_yet_keeps_waiting(entry):
    comfy = Comfy([entry, entry, VIDEO_DONE])
    assert render(comfy) == (b"bytes", "clip.mp4", "video/mp4")
    assert comfy.counts["history"] == 3


@pytest.mark.parametrize(
    "hiccup",
    [
        requests.ReadTimeout("read timed out"),
        requests.ConnectionError("connection reset"),
        FakeResponse(None, status_code=502, text="Bad Gateway"),
        FakeResponse(None, text="<html>not json</html>"),
        FakeResponse(["not", "an", "object"]),
    ],
)
def test_one_failed_progress_check_does_not_abandon_the_render(hiccup):
    comfy = Comfy([None, hiccup, None, VIDEO_DONE])
    assert render(comfy) == (b"bytes", "clip.mp4", "video/mp4")
    assert comfy.counts["history"] == 4


def test_four_failed_checks_in_a_row_are_survived_and_five_are_not():
    down = requests.ReadTimeout("read timed out")
    comfy = Comfy([down, down, down, down, VIDEO_DONE])
    assert render(comfy) == (b"bytes", "clip.mp4", "video/mp4")

    comfy = Comfy([None, down, down, down, down, down, VIDEO_DONE])
    assert failure(comfy) == "ComfyUI stopped answering while the video was rendering"
    assert comfy.counts["history"] == 6
    assert comfy.counts["view"] == 0


def test_failed_checks_only_count_when_they_come_in_a_row():
    down = requests.ConnectionError("refused")
    comfy = Comfy([down, down, down, None, down, down, down, None, down, down, VIDEO_DONE])
    assert render(comfy) == (b"bytes", "clip.mp4", "video/mp4")


def test_a_prompt_comfyui_has_no_record_of_is_given_up_as_lost():
    """After a restart ComfyUI knows neither the prompt's history nor its place in
    the queue. Three looks at the queue, five checks apart, settle it."""
    comfy = Comfy([None], queue=[None])
    assert failure(comfy) == "ComfyUI no longer has this job (it may have restarted)"
    assert comfy.counts == {"history": 15, "queue": 3, "view": 0, "free": 0}


@pytest.mark.parametrize("place", ["pending", "running"])
def test_a_prompt_still_in_comfyuis_queue_is_waited_for(place):
    comfy = Comfy([None] * 40 + [VIDEO_DONE], queue=[place])
    assert render(comfy) == (b"bytes", "clip.mp4", "video/mp4")
    assert comfy.counts["queue"] == 8


def test_the_queue_not_answering_never_counts_as_the_prompt_being_gone():
    broken = [
        requests.ConnectionError("refused"),
        FakeResponse(None, status_code=500),
        FakeResponse(None, text="not json"),
        FakeResponse(["not", "an", "object"]),
    ]
    comfy = Comfy([None] * 40 + [VIDEO_DONE], queue=broken)
    assert render(comfy) == (b"bytes", "clip.mp4", "video/mp4")
    assert comfy.counts["queue"] == 8


def test_finding_the_prompt_again_starts_the_count_over():
    comfy = Comfy(
        [None] * 30 + [VIDEO_DONE], queue=[None, None, "pending", None, None, "running"]
    )
    assert render(comfy) == (b"bytes", "clip.mp4", "video/mp4")

    comfy = Comfy([None], queue=[None, None, "pending", None, None, None])
    assert failure(comfy) == "ComfyUI no longer has this job (it may have restarted)"
    assert comfy.counts["queue"] == 6


def test_a_timeout_names_the_prompt_so_the_file_can_be_found():
    comfy = Comfy([None], queue=["running"])
    message = failure(comfy, timeout=0.05)
    assert message == (
        "MiniMax H3 generation did not finish within 0.05 seconds (ComfyUI prompt p)"
    )


def test_a_timeout_takes_a_waiting_prompt_out_of_comfyuis_queue_but_stops_nothing():
    """A prompt that never started would render later with nobody waiting. One
    that is rendering is left to finish, so its file can still be recovered."""
    comfy = Comfy([None], queue=["running"])
    failure(comfy, timeout=0.05)
    assert [path for path, _ in comfy.posted] == ["/prompt", "/queue"]
    assert comfy.posted[1][1] == {"delete": ["p"]}


def test_a_portrait_that_times_out_is_taken_out_of_comfyuis_queue_too(monkeypatch):
    from open_webui.utils.videos import portrait as portrait_module

    monkeypatch.setattr(portrait_module, "PORTRAIT_TIMEOUT", 0.05)
    comfy = Comfy([None], queue=["pending"])
    client, _ = make_client(comfy)
    with pytest.raises(ComfyUIVideoError, match="^The portrait did not finish within"):
        asyncio.run(generate_portrait(client, "a portrait", 1))
    assert [path for path, _ in comfy.posted] == ["/free", "/prompt", "/queue", "/free"]
    assert comfy.posted[2][1] == {"delete": ["p"]}


def test_a_failure_other_than_a_timeout_leaves_comfyuis_queue_alone():
    interrupted = {"status": {"status_str": "error", "messages": [["execution_interrupted", {}]]}}
    for comfy in (Comfy([interrupted]), Comfy([None], queue=[None])):
        failure(comfy)
        assert [path for path, _ in comfy.posted] == ["/prompt"]


def test_the_caller_is_told_the_prompt_id_as_soon_as_comfyui_accepts_the_workflow():
    seen = []

    def handler(method, url, kwargs):
        if "/history/" in url:
            # By the first progress check the caller already knows the id.
            assert seen == ["p"]
        return comfy(method, url, kwargs)

    comfy = Comfy([VIDEO_DONE])
    client, _ = make_client(handler)
    result = asyncio.run(client.generate("prompt", "16:9", 0.2, 3, 7, on_queued=seen.append))
    assert result == (b"bytes", "clip.mp4", "video/mp4")
    assert seen == ["p"]


def test_a_callback_that_fails_does_not_cost_the_render():
    def broken(prompt_id):
        raise RuntimeError("could not record it")

    client, _ = make_client(Comfy([VIDEO_DONE]))
    result = asyncio.run(client.generate("prompt", "16:9", 0.2, 3, 7, on_queued=broken))
    assert result == (b"bytes", "clip.mp4", "video/mp4")


def cancel(comfy, interrupt_running):
    client, session = make_client(comfy)
    assert asyncio.run(client.cancel_prompt("p", interrupt_running=interrupt_running)) is None
    return session


def test_cancelling_a_rendering_prompt_interrupts_exactly_that_prompt():
    comfy = Comfy([None], queue=["running"])
    session = cancel(comfy, interrupt_running=True)
    assert session.paths() == [("POST", "/queue"), ("GET", "/queue"), ("POST", "/interrupt")]
    assert comfy.posted == [("/queue", {"delete": ["p"]}), ("/interrupt", {"prompt_id": "p"})]
    # A hung ComfyUI must not hold the cancel request for long.
    assert {kwargs["timeout"] for _, _, kwargs in session.calls} == {10}


@pytest.mark.parametrize("place", ["pending", None])
def test_cancelling_never_interrupts_someone_elses_render(place):
    """Something else is rendering (the fake always lists another prompt as
    running when ours is not): only our own queue entry may be touched."""
    comfy = Comfy([None], queue=[place])
    cancel(comfy, interrupt_running=True)
    assert comfy.posted == [("/queue", {"delete": ["p"]})]


def test_cancelling_without_interrupting_only_removes_the_queue_entry():
    comfy = Comfy([None], queue=["running"])
    session = cancel(comfy, interrupt_running=False)
    assert session.paths() == [("POST", "/queue")]


@pytest.mark.parametrize(
    "answer",
    [
        requests.ConnectionError("refused"),
        requests.ReadTimeout("hung"),
        FakeResponse(None, status_code=500),
    ],
)
def test_cancelling_never_raises_whatever_comfyui_does(answer):
    def handler(method, url, kwargs):
        if isinstance(answer, Exception):
            raise answer
        return answer

    session = cancel(handler, interrupt_running=True)
    # It stopped at the first thing that went wrong rather than pressing on.
    assert session.paths() == [("POST", "/queue")]


def test_a_queue_that_cannot_be_read_means_nothing_is_interrupted():
    comfy = Comfy([None], queue=[FakeResponse(None, text="not json")])
    cancel(comfy, interrupt_running=True)
    assert comfy.posted == [("/queue", {"delete": ["p"]})]


def test_the_wait_pauses_for_the_poll_interval_between_checks():
    pauses = []

    async def record(seconds):
        pauses.append(seconds)

    session = ScriptedSession(Comfy([None, None, VIDEO_DONE]))
    client = ComfyUIVideoClient(
        "http://comfyui:8188", session=session, poll_interval=2.0, sleep=record
    )
    asyncio.run(client.generate("prompt", "16:9", 0.2, 3, 7))
    assert pauses == [2.0, 2.0]


def test_a_dropped_download_is_tried_again_because_nothing_else_would_collect_it():
    clip = FakeResponse(content=b"bytes", content_type="video/mp4")
    dropped = requests.ConnectionError("connection reset")
    comfy = Comfy([VIDEO_DONE], view=[dropped, dropped, clip])
    assert render(comfy) == (b"bytes", "clip.mp4", "video/mp4")
    assert comfy.counts["view"] == 3

    comfy = Comfy([VIDEO_DONE], view=[dropped, dropped, dropped, clip])
    with pytest.raises(ComfyUIUnavailableError):
        render(comfy)
    assert comfy.counts["view"] == 3


def test_a_download_cut_off_halfway_is_tried_again_too():
    """requests reports a connection lost mid-file as its own kind of error."""
    clip = FakeResponse(content=b"bytes", content_type="video/mp4")
    cut = requests.exceptions.ChunkedEncodingError("connection broken")
    comfy = Comfy([VIDEO_DONE], view=[cut, clip])
    assert render(comfy) == (b"bytes", "clip.mp4", "video/mp4")
    assert comfy.counts["view"] == 2

    comfy = Comfy([VIDEO_DONE], view=[cut, cut, cut, clip])
    with pytest.raises(requests.exceptions.ChunkedEncodingError):
        render(comfy)
    assert comfy.counts["view"] == 3


def test_a_download_comfyui_refuses_is_not_retried():
    comfy = Comfy([VIDEO_DONE], view=[FakeResponse(None, status_code=404)])
    assert failure(comfy) == "ComfyUI could not return the finished video (HTTP 404)"
    assert comfy.counts["view"] == 1


def portrait(comfy):
    client, _ = make_client(comfy)
    return asyncio.run(generate_portrait(client, "a portrait", 1))


def test_a_portrait_goes_through_the_same_wait_and_frees_memory_both_sides():
    comfy = Comfy(
        [None, PORTRAIT_DONE], view=[FakeResponse(content=b"png", content_type="image/png")]
    )
    assert portrait(comfy) == (b"png", "portrait.png", "image/png")
    assert comfy.counts["free"] == 2
    assert [path for path, _ in comfy.posted] == ["/free", "/prompt", "/free"]
    assert comfy.posted[0][1] == {"unload_models": True, "free_memory": True}


def test_an_interrupted_portrait_fails_at_once_and_still_frees_memory():
    interrupted = {
        "outputs": {},
        "status": {"status_str": "error", "messages": [["execution_interrupted", {}]]},
    }
    comfy = Comfy([interrupted])
    with pytest.raises(ComfyUIVideoError, match="interrupted in ComfyUI"):
        portrait(comfy)
    assert (comfy.counts["history"], comfy.counts["free"]) == (1, 2)


def test_a_portrait_that_saved_nothing_or_was_lost_says_portrait():
    nothing = {"outputs": {}, "status": {"status_str": "success"}}
    with pytest.raises(ComfyUIVideoError, match="^ComfyUI finished without producing a portrait$"):
        portrait(Comfy([nothing]))
    down = requests.ConnectionError("refused")
    with pytest.raises(
        ComfyUIVideoError, match="^ComfyUI stopped answering while the portrait was rendering$"
    ):
        portrait(Comfy([down]))


def test_a_portrait_timeout_keeps_its_wording(monkeypatch):
    from open_webui.utils.videos import portrait as portrait_module

    monkeypatch.setattr(portrait_module, "PORTRAIT_TIMEOUT", 0)
    with pytest.raises(ComfyUIVideoError, match="^The portrait did not finish within 0 seconds$"):
        portrait(Comfy([None]))
