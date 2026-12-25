"""The image router's fork-added logic and its Automatic1111/Forge request.

Nothing here talks to a real image backend: ``requests.get``/``requests.post`` on the
router module and ``upload_image`` are replaced, so the tests see exactly what the
router would have sent and what it does with each kind of answer.

Each test drives its own event loop rather than using pytest-asyncio, which is not
installed in the runtime image.
"""

import asyncio
import base64
import logging
import threading
from types import SimpleNamespace

import pytest

from open_webui.routers import images

# What A1111 returns for one picture: base64 without a data: prefix.
PNG_B64 = base64.b64encode(b"not-really-a-png").decode()


def make_request(**config):
    """A request carrying only the settings the router reads."""
    defaults = dict(
        ENABLE_IMAGE_GENERATION=True,
        IMAGE_GENERATION_ENGINE="automatic1111",
        IMAGE_GENERATION_MODEL="",
        IMAGE_SIZE="512x768",
        IMAGE_STEPS=20,
        AUTOMATIC1111_BASE_URL="http://forge.test",
        AUTOMATIC1111_API_AUTH=None,
        AUTOMATIC1111_PARAMS={},
        USER_PERMISSIONS={},
    )
    defaults.update(config)
    return SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(config=SimpleNamespace(**defaults)))
    )


class FakeResponse:
    """The parts of requests.Response the router touches."""

    def __init__(self, status_code=200, body=None, text=None, headers=None):
        self.status_code = status_code
        self._body = body
        self.text = text if text is not None else ""
        self.headers = headers or {}
        self.content = b""

    @property
    def ok(self):
        return self.status_code < 400

    def json(self):
        if self._body is None:
            raise ValueError("Expecting value: line 1 column 1 (char 0)")
        return self._body

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError(f"{self.status_code} Server Error")


ADMIN = SimpleNamespace(id="u1", role="admin")


def on_event_loop():
    """Whether the caller runs on the event loop's thread, where blocking stalls the app."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


@pytest.fixture
def backend(monkeypatch):
    """Record every HTTP call and upload; answer txt2img with one picture by default.

    A GET is unexpected unless a test sets ``get_response``. ``on_loop`` holds, for
    each HTTP call in order, whether it was made on the event loop's thread.
    """
    calls = SimpleNamespace(
        posts=[],
        gets=[],
        uploads=[],
        on_loop=[],
        post_response=FakeResponse(body={"images": [PNG_B64], "info": "{}"}),
        get_response=None,
    )

    def fake_post(*args, **kwargs):
        calls.posts.append(kwargs)
        calls.on_loop.append(on_event_loop())
        return calls.post_response

    def fake_get(*args, **kwargs):
        calls.gets.append(kwargs)
        calls.on_loop.append(on_event_loop())
        if calls.get_response is None:
            raise AssertionError("the image router made an unexpected GET")
        if isinstance(calls.get_response, Exception):
            raise calls.get_response
        return calls.get_response

    def fake_upload(request, image_data, content_type, metadata, user, db=None):
        calls.uploads.append(
            SimpleNamespace(
                image_data=image_data, content_type=content_type, metadata=metadata
            )
        )
        return SimpleNamespace(id="f1"), "/api/v1/files/f1/content"

    monkeypatch.setattr(images.requests, "post", fake_post)
    monkeypatch.setattr(images.requests, "get", fake_get)
    monkeypatch.setattr(images, "upload_image", fake_upload)
    return calls


def generate(request, **form):
    form.setdefault("prompt", "a lighthouse at dusk")
    return asyncio.run(
        images.image_generations(
            request, images.CreateImageForm(**form), user=ADMIN
        )
    )


# --- text helpers -----------------------------------------------------------


def test_text_content_of_a_string_is_stripped():
    assert images._get_text_content("  a red door \n") == "a red door"


def test_text_content_of_a_list_joins_only_the_text_parts():
    content = [
        {"type": "text", "text": " a red door "},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
        "stray string",
        {"type": "text", "text": None},
        {"type": "text", "text": "in the rain"},
    ]
    assert images._get_text_content(content) == "a red door in the rain"


@pytest.mark.parametrize("content", [None, 7, {"type": "text", "text": "x"}])
def test_text_content_of_anything_else_is_empty(content):
    assert images._get_text_content(content) == ""


def test_stored_image_prompt_takes_the_first_image_file_with_a_prompt():
    files = [
        "not a dict",
        {"type": "file", "prompt": "a document, not an image"},
        {"type": "image", "prompt": "   "},
        {"type": "image", "prompt": 42},
        {"type": "image", "prompt": "  a red door  "},
        {"type": "image", "prompt": "a later image"},
    ]
    assert images._get_stored_image_prompt(files) == "a red door"


@pytest.mark.parametrize("files", [None, "image", {"type": "image", "prompt": "x"}, []])
def test_stored_image_prompt_is_none_without_a_usable_list(files):
    assert images._get_stored_image_prompt(files) is None


# --- which prompt a regeneration uses ----------------------------------------


def chat_with(messages):
    return SimpleNamespace(chat={"history": {"messages": messages}})


@pytest.fixture
def stored_chat(monkeypatch):
    """Make chat "c1" of user "u1" hold the given messages; every other lookup misses."""
    lookups = []

    def install(messages):
        def fake_lookup(chat_id, user_id):
            lookups.append((chat_id, user_id))
            if (chat_id, user_id) == ("c1", "u1"):
                return chat_with(messages)
            return None

        monkeypatch.setattr(images.Chats, "get_chat_by_id_and_user_id", fake_lookup)
        return lookups

    return install


def regeneration_form(**fields):
    fields.setdefault("prompt", "what the browser sent")
    return images.CreateImageForm(**fields)


def test_regeneration_without_ids_does_not_look_anything_up(stored_chat):
    lookups = stored_chat({})
    assert images._resolve_regeneration_prompt(regeneration_form(), ADMIN) == (
        None,
        None,
    )
    assert images._resolve_regeneration_prompt(
        regeneration_form(chat_id="c1"), ADMIN
    ) == (None, None)
    assert lookups == []


def test_regeneration_for_a_chat_the_user_does_not_own_resolves_nothing(stored_chat):
    lookups = stored_chat({"m1": {"content": "Alex opens the red door."}})
    form = regeneration_form(chat_id="someone-elses", message_id="m1")
    assert images._resolve_regeneration_prompt(form, ADMIN) == (None, None)
    assert lookups == [("someone-elses", "u1")]


def test_regeneration_prefers_the_prompt_stored_with_the_image(stored_chat):
    stored_chat(
        {
            "m1": {
                "content": "Alex opens the red door.",
                "files": [{"type": "image", "prompt": "a red door, oil painting"}],
            }
        }
    )
    form = regeneration_form(chat_id="c1", message_id="m1")
    assert images._resolve_regeneration_prompt(form, ADMIN) == (
        "a red door, oil painting",
        "message",
    )


def test_regeneration_falls_back_to_the_message_text(stored_chat):
    stored_chat({"m1": {"content": " Sam waits by the harbour. ", "files": []}})
    form = regeneration_form(chat_id="c1", message_id="m1")
    assert images._resolve_regeneration_prompt(form, ADMIN) == (
        "Sam waits by the harbour.",
        "assistant",
    )


def test_regeneration_for_an_unknown_message_resolves_nothing(stored_chat):
    stored_chat({"m1": {"content": "Sam waits by the harbour."}})
    form = regeneration_form(chat_id="c1", message_id="gone")
    assert images._resolve_regeneration_prompt(form, ADMIN) == (None, None)


def test_generate_endpoint_sends_the_stored_prompt_not_the_browsers(
    backend, stored_chat
):
    stored_chat(
        {"m1": {"files": [{"type": "image", "prompt": "a red door, oil painting"}]}}
    )
    form = regeneration_form(chat_id="c1", message_id="m1", model="modelA.safetensors")

    result = asyncio.run(images.generate_images(make_request(), form, user=ADMIN))

    assert result == [{"url": "/api/v1/files/f1/content"}]
    assert backend.posts[0]["json"]["prompt"] == "a red door, oil painting"


def test_generate_endpoint_keeps_the_browsers_prompt_when_nothing_is_stored(
    backend, stored_chat
):
    stored_chat({})
    form = regeneration_form(model="modelA.safetensors")

    asyncio.run(images.generate_images(make_request(), form, user=ADMIN))

    assert backend.posts[0]["json"]["prompt"] == "what the browser sent"


def test_generate_endpoint_refuses_when_image_generation_is_off(backend):
    request = make_request(ENABLE_IMAGE_GENERATION=False)

    with pytest.raises(images.HTTPException) as failure:
        asyncio.run(images.generate_images(request, regeneration_form(), user=ADMIN))

    assert failure.value.status_code == 403
    assert backend.posts == []


# --- the Automatic1111 / Forge request ---------------------------------------


def test_a1111_request_for_a_picked_model(backend):
    result = generate(make_request(), model="modelA.safetensors", n=2)

    assert result == [{"url": "/api/v1/files/f1/content"}]
    assert backend.gets == []
    assert len(backend.posts) == 1

    post = backend.posts[0]
    assert post["url"] == "http://forge.test/sdapi/v1/txt2img"
    assert post["headers"] == {"authorization": ""}
    assert post["json"] == {
        "prompt": "a lighthouse at dusk",
        "batch_size": 2,
        "width": 512,
        "height": 768,
        "steps": 20,
        "override_settings": {"sd_model_checkpoint": "modelA.safetensors"},
        "override_settings_restore_afterwards": True,
    }


def test_a1111_result_is_uploaded_with_the_request_and_backend_info(backend):
    generate(make_request(), model="modelA.safetensors")

    (upload,) = backend.uploads
    assert upload.image_data == b"not-really-a-png"
    assert upload.content_type == "image/png"
    assert upload.metadata["prompt"] == "a lighthouse at dusk"
    assert upload.metadata["info"] == "{}"


def test_a1111_metadata_from_the_chat_reaches_the_upload(backend):
    asyncio.run(
        images.image_generations(
            make_request(),
            images.CreateImageForm(prompt="a lighthouse", model="modelA.safetensors"),
            metadata={"chat_id": "c1", "message_id": "m1"},
            user=ADMIN,
        )
    )

    assert backend.uploads[0].metadata["chat_id"] == "c1"
    assert backend.uploads[0].metadata["message_id"] == "m1"


def test_a1111_returns_one_url_per_image(backend):
    backend.post_response = FakeResponse(
        body={"images": [PNG_B64, PNG_B64, PNG_B64], "info": "{}"}
    )

    result = generate(make_request(), model="modelA.safetensors", n=3)

    assert result == [{"url": "/api/v1/files/f1/content"}] * 3
    assert len(backend.uploads) == 3


def test_a1111_negative_prompt_is_sent_only_when_given(backend):
    generate(make_request(), model="modelA.safetensors")
    generate(make_request(), model="modelA.safetensors", negative_prompt="blurry")

    assert "negative_prompt" not in backend.posts[0]["json"]
    assert backend.posts[1]["json"]["negative_prompt"] == "blurry"


def test_a1111_steps_from_the_request_beat_the_configured_steps(backend):
    generate(make_request(), model="modelA.safetensors", steps=8)

    assert backend.posts[0]["json"]["steps"] == 8


def test_a1111_sends_no_steps_when_none_are_configured_or_asked_for(backend):
    generate(make_request(IMAGE_STEPS=None), model="modelA.safetensors")

    assert "steps" not in backend.posts[0]["json"]


def test_a1111_size_from_the_request_beats_the_configured_size(backend):
    generate(make_request(), model="modelA.safetensors", size="640x480")

    payload = backend.posts[0]["json"]
    assert (payload["width"], payload["height"]) == (640, 480)


def test_a1111_size_falls_back_to_512_square_when_none_is_configured(backend):
    generate(make_request(IMAGE_SIZE=""), model="modelA.safetensors")

    payload = backend.posts[0]["json"]
    assert (payload["width"], payload["height"]) == (512, 512)


def test_a1111_additional_parameters_are_merged_into_the_request(backend):
    request = make_request(AUTOMATIC1111_PARAMS={"cfg_scale": 5, "steps": 30})

    generate(request, model="modelA.safetensors")

    payload = backend.posts[0]["json"]
    assert payload["cfg_scale"] == 5
    # The admin's parameters are applied last, so they win over the Steps setting.
    assert payload["steps"] == 30
    assert payload["override_settings"] == {"sd_model_checkpoint": "modelA.safetensors"}


def test_a1111_basic_auth_header_is_built_from_the_configured_credentials(backend):
    request = make_request(AUTOMATIC1111_API_AUTH="alex:example")

    generate(request, model="modelA.safetensors")

    expected = "Basic " + base64.b64encode(b"alex:example").decode()
    assert backend.posts[0]["headers"] == {"authorization": expected}


def test_an_empty_engine_setting_means_automatic1111(backend):
    generate(make_request(IMAGE_GENERATION_ENGINE=""), model="modelA.safetensors")

    assert backend.posts[0]["url"] == "http://forge.test/sdapi/v1/txt2img"


# --- decoding what a backend returned ----------------------------------------


def test_image_data_from_bare_base64_is_a_png():
    assert images.get_image_data(PNG_B64) == (b"not-really-a-png", "image/png")


def test_image_data_from_a_data_url_keeps_its_mime_type():
    data_url = "data:image/webp;base64," + PNG_B64
    assert images.get_image_data(data_url) == (b"not-really-a-png", "image/webp")


def test_image_data_from_a_url_is_fetched(monkeypatch):
    response = FakeResponse(headers={"content-type": "image/jpeg"})
    response.content = b"jpeg-bytes"
    monkeypatch.setattr(images.requests, "get", lambda *a, **k: response)

    assert images.get_image_data("http://images.test/a.jpg") == (
        b"jpeg-bytes",
        "image/jpeg",
    )


def test_image_data_from_a_url_that_is_not_an_image_is_a_pair_of_nones(monkeypatch):
    # Every caller unpacks two values, so a bare None would raise a TypeError.
    response = FakeResponse(headers={"content-type": "text/html"})
    monkeypatch.setattr(images.requests, "get", lambda *a, **k: response)

    assert images.get_image_data("http://images.test/a") == (None, None)


def test_image_data_that_cannot_be_decoded_is_a_pair_of_nones():
    # Three characters are not a whole base64 group, so decoding fails.
    assert images.get_image_data("data:image/png;base64,abc") == (None, None)


def test_upload_refuses_missing_image_data_with_a_readable_reason():
    with pytest.raises(ValueError, match="no usable image data"):
        images.upload_image(make_request(), None, None, {}, ADMIN)


# --- the reason a backend gives for a failure ---------------------------------

PROXY_BUSY = {"error": "Forge took too long to load, please try again"}
FORGE_CRASH = {
    "error": "RuntimeError",
    "detail": "",
    "body": "",
    "errors": "CUDA out of memory",
}
FORGE_REFUSAL = {"error": "HTTPException", "detail": "Sampler not found", "errors": ""}


@pytest.mark.parametrize(
    "response, expected",
    [
        (FakeResponse(503, PROXY_BUSY), PROXY_BUSY["error"]),
        (FakeResponse(500, FORGE_CRASH), "CUDA out of memory"),
        (FakeResponse(404, FORGE_REFUSAL), "Sampler not found"),
        (FakeResponse(400, {"error": {"message": " bad size "}}), "bad size"),
        (FakeResponse(422, {"detail": "prompt is required"}), "prompt is required"),
        (FakeResponse(500, {"message": "quota exceeded"}), "quota exceeded"),
        # Nothing readable in the body: the caller's own reason is used.
        (FakeResponse(500, {"error": {"code": 7}}), "the fallback"),
        (FakeResponse(500, {"detail": [{"msg": "x"}]}), "the fallback"),
        (FakeResponse(500, ["not", "an", "object"]), "the fallback"),
        (FakeResponse(502, None, text=""), "the fallback"),
        (None, "the fallback"),
    ],
)
def test_upstream_error_detail_finds_the_readable_reason(response, expected):
    assert images._upstream_error_detail(response, "the fallback") == expected


def test_upstream_error_detail_of_a_non_json_body_is_its_status_and_start():
    page = "<html><body>Bad Gateway</body></html>" + "x" * 500
    detail = images._upstream_error_detail(FakeResponse(502, None, text=page), "f")

    assert detail.startswith("HTTP 502: <html><body>Bad Gateway")
    assert len(detail) == len("HTTP 502: ") + 200


def test_upstream_error_detail_accepts_an_exception_as_the_fallback():
    error = RuntimeError("503 Server Error")
    assert images._upstream_error_detail(None, error) == "503 Server Error"


def generation_failure(request=None, **form):
    form.setdefault("model", "modelA.safetensors")
    with pytest.raises(images.HTTPException) as failure:
        generate(request or make_request(), **form)
    assert failure.value.status_code == 400
    return failure.value


@pytest.mark.parametrize(
    "response, reason",
    [
        (FakeResponse(503, PROXY_BUSY), PROXY_BUSY["error"]),
        (FakeResponse(500, FORGE_CRASH), "CUDA out of memory"),
        (FakeResponse(404, FORGE_REFUSAL), "Sampler not found"),
        (FakeResponse(502, None, text="Bad Gateway"), "HTTP 502: Bad Gateway"),
        (FakeResponse(500, None), "The image backend answered HTTP 500"),
    ],
)
def test_a1111_failure_reports_the_backends_reason(backend, response, reason):
    backend.post_response = response

    failure = generation_failure()

    assert failure.detail == f"[ERROR: {reason}]"
    assert backend.uploads == []


def test_a1111_answer_without_images_is_a_failure_not_a_crash(backend):
    backend.post_response = FakeResponse(200, {"info": "{}"})

    assert "returned no images" in generation_failure().detail


def test_a1111_answer_without_images_reports_a_reason_the_body_gives(backend):
    backend.post_response = FakeResponse(200, {"error": "queue is full"})

    assert generation_failure().detail == "[ERROR: queue is full]"


def test_a1111_answer_that_is_not_json_is_a_failure_not_a_crash(backend):
    backend.post_response = FakeResponse(200, None, text="<html>ok</html>")

    assert generation_failure().detail.startswith("[ERROR: Expecting value")


def test_failure_after_a_good_answer_reports_the_failure_not_the_answer(
    backend, monkeypatch
):
    # The backend answered 200 with a picture; saving it is what went wrong.
    def failing_upload(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(images, "upload_image", failing_upload)

    assert generation_failure().detail == "[ERROR: disk full]"


def test_a1111_picture_that_cannot_be_decoded_is_reported_readably(monkeypatch):
    # The real upload_image runs here: it must refuse before it stores anything.
    response = FakeResponse(200, {"images": ["abc"], "info": "{}"})
    monkeypatch.setattr(images.requests, "post", lambda *a, **k: response)

    assert "no usable image data" in generation_failure().detail


def test_connection_failure_reports_the_exception(monkeypatch):
    def refused(*args, **kwargs):
        raise ConnectionError("connection refused")

    monkeypatch.setattr(images.requests, "post", refused)

    assert generation_failure().detail == "[ERROR: connection refused]"


def test_chat_status_line_shows_the_backends_reason(backend):
    # Chat image generation reads the router's failure through this helper.
    from open_webui.utils.middleware import image_failure_status

    backend.post_response = FakeResponse(503, PROXY_BUSY)

    assert image_failure_status(generation_failure()) == (
        "Image generation failed: Forge took too long to load, please try again"
    )


# --- image edits report failures the same way ---------------------------------


def edit_failure(monkeypatch, response):
    request = make_request(
        IMAGE_EDIT_ENGINE="openai",
        IMAGE_EDIT_MODEL="edit-model",
        IMAGE_EDIT_SIZE="",
        IMAGES_EDIT_OPENAI_API_BASE_URL="http://edits.test/v1",
        IMAGES_EDIT_OPENAI_API_KEY="",
        IMAGES_EDIT_OPENAI_API_VERSION="",
    )
    posts = []

    def fake_post(*args, **kwargs):
        posts.append(kwargs)
        return response

    monkeypatch.setattr(images.requests, "post", fake_post)
    monkeypatch.setattr(images, "ENABLE_FORWARD_USER_INFO_HEADERS", False)
    form = images.EditImageForm(
        image="data:image/png;base64," + PNG_B64, prompt="make the door blue"
    )

    with pytest.raises(images.HTTPException) as failure:
        asyncio.run(images.image_edits(request, form, user=ADMIN))

    assert posts[0]["url"] == "http://edits.test/v1/images/edits"
    assert failure.value.status_code == 400
    return failure.value.detail


@pytest.mark.parametrize(
    "response, reason",
    [
        (FakeResponse(400, {"error": {"message": "bad size"}}), "bad size"),
        (FakeResponse(503, {"error": "edit backend is busy"}), "edit backend is busy"),
        (FakeResponse(502, None, text="Bad Gateway"), "HTTP 502: Bad Gateway"),
    ],
)
def test_edit_failure_reports_the_backends_reason(monkeypatch, response, reason):
    assert edit_failure(monkeypatch, response) == f"[ERROR: {reason}]"


def test_edit_failure_after_a_good_answer_reports_the_failure(monkeypatch):
    # 200 without the expected "data": the KeyError is the message, not the body.
    detail = edit_failure(monkeypatch, FakeResponse(200, {"created": 1}))

    assert detail == "[ERROR: 'data']"


# --- slow backend calls stay off the event loop --------------------------------
#
# The Forge proxy holds every request, GETs included, until Forge has started.
# A blocking call on the event loop would freeze the whole app for that time.



def loaded():
    """Forge's answer to "which checkpoint is loaded". Fresh each time: the router edits it."""
    return FakeResponse(body={"sd_model_checkpoint": "loaded.safetensors"})


def test_a1111_without_a_picked_model_uses_the_loaded_checkpoint(backend):
    backend.get_response = loaded()

    result = generate(make_request())

    assert result == [{"url": "/api/v1/files/f1/content"}]
    assert backend.gets == [
        {
            "url": "http://forge.test/sdapi/v1/options",
            "headers": {"authorization": ""},
            "timeout": 120,
        }
    ]
    payload = backend.posts[0]["json"]
    assert payload["override_settings"] == {"sd_model_checkpoint": "loaded.safetensors"}
    assert payload["override_settings_restore_afterwards"] is True
    assert backend.posts[0]["timeout"] == 180


def test_a1111_generation_makes_no_http_call_on_the_event_loop(backend):
    backend.get_response = loaded()

    generate(make_request())

    assert backend.on_loop == [False, False]  # the checkpoint question, then txt2img


def test_app_keeps_running_while_forge_is_asked_for_its_checkpoint(
    backend, monkeypatch
):
    released = threading.Event()

    def held_get(*args, **kwargs):
        # Only another task on the event loop can release this, as the proxy
        # holds the request while Forge starts.
        if not released.wait(timeout=5):
            raise TimeoutError("the event loop was blocked by the checkpoint question")
        return loaded()

    async def scenario():
        generation = asyncio.create_task(
            images.image_generations(
                make_request(), images.CreateImageForm(prompt="a lighthouse"), user=ADMIN
            )
        )
        await asyncio.sleep(0.05)
        released.set()
        return await generation

    monkeypatch.setattr(images.requests, "get", held_get)
    assert asyncio.run(scenario()) == [{"url": "/api/v1/files/f1/content"}]


def test_a1111_checkpoint_question_that_fails_stops_the_generation(backend):
    backend.get_response = ConnectionError("connection refused")
    request = make_request()

    failure = generation_failure(request, model=None)

    assert failure.detail == "[ERROR: connection refused]"
    assert backend.posts == []
    # A backend that is down for a moment must not switch the feature off.
    assert request.app.state.config.ENABLE_IMAGE_GENERATION is True


@pytest.mark.parametrize(
    "answer, reason",
    [
        # The proxy gave up waiting for Forge to start.
        (FakeResponse(503, PROXY_BUSY), PROXY_BUSY["error"]),
        (FakeResponse(502, None, text="Bad Gateway"), "HTTP 502: Bad Gateway"),
        # A good answer that lacks the setting: the exception is all there is.
        (FakeResponse(200, {}), "'sd_model_checkpoint'"),
    ],
)
def test_a1111_checkpoint_question_reports_the_backends_reason(
    backend, answer, reason
):
    backend.get_response = answer

    failure = generation_failure(model=None)

    assert failure.detail == f"[ERROR: {reason}]"
    assert backend.posts == []


def test_openai_engine_without_a_picked_model_uses_the_configured_default(backend):
    backend.post_response = FakeResponse(body={"data": [{"b64_json": PNG_B64}]})
    request = make_request(
        IMAGE_GENERATION_ENGINE="openai",
        IMAGES_OPENAI_API_BASE_URL="http://openai.test/v1",
        IMAGES_OPENAI_API_KEY="",
        IMAGES_OPENAI_API_VERSION="",
        IMAGES_OPENAI_API_PARAMS={},
    )

    result = generate(request)

    assert result == [{"url": "/api/v1/files/f1/content"}]
    assert backend.gets == []
    assert backend.posts[0]["url"] == "http://openai.test/v1/images/generations"
    assert backend.posts[0]["json"]["model"] == "dall-e-2"
    assert backend.on_loop == [False]


def settings_form(**overrides):
    """What the admin Images page saves, with every field the router requires."""
    fields = dict(
        ENABLE_IMAGE_GENERATION=True,
        ENABLE_IMAGE_PROMPT_GENERATION=True,
        IMAGE_GENERATION_ENGINE="automatic1111",
        IMAGE_GENERATION_MODEL="modelB.safetensors",
        IMAGE_SIZE="512x768",
        IMAGE_STEPS=20,
        IMAGES_OPENAI_API_BASE_URL="",
        IMAGES_OPENAI_API_KEY="",
        IMAGES_OPENAI_API_VERSION="",
        IMAGES_OPENAI_API_PARAMS={},
        AUTOMATIC1111_BASE_URL="http://forge.test",
        AUTOMATIC1111_API_AUTH=None,
        AUTOMATIC1111_PARAMS={"cfg_scale": 5},
        COMFYUI_BASE_URL="http://comfy.test/",
        COMFYUI_API_KEY="",
        COMFYUI_WORKFLOW="",
        COMFYUI_WORKFLOW_NODES=[],
        IMAGES_GEMINI_API_BASE_URL="",
        IMAGES_GEMINI_API_KEY="",
        IMAGES_GEMINI_ENDPOINT_METHOD="",
        ENABLE_IMAGE_EDIT=False,
        IMAGE_EDIT_ENGINE="openai",
        IMAGE_EDIT_MODEL="",
        IMAGE_EDIT_SIZE="",
        IMAGES_EDIT_OPENAI_API_BASE_URL="",
        IMAGES_EDIT_OPENAI_API_KEY="",
        IMAGES_EDIT_OPENAI_API_VERSION="",
        IMAGES_EDIT_GEMINI_API_BASE_URL="",
        IMAGES_EDIT_GEMINI_API_KEY="",
        IMAGES_EDIT_COMFYUI_BASE_URL="",
        IMAGES_EDIT_COMFYUI_API_KEY="",
        IMAGES_EDIT_COMFYUI_WORKFLOW="",
        IMAGES_EDIT_COMFYUI_WORKFLOW_NODES=[],
    )
    fields.update(overrides)
    return images.ImagesConfig(**fields)


def save_settings(request, **overrides):
    return asyncio.run(
        images.update_config(request, settings_form(**overrides), user=ADMIN)
    )


def test_saving_settings_switches_the_checkpoint_off_the_event_loop(backend):
    backend.get_response = loaded()
    backend.post_response = FakeResponse(body={})
    request = make_request()

    saved = save_settings(request)

    assert saved["IMAGE_GENERATION_MODEL"] == "modelB.safetensors"
    assert saved["AUTOMATIC1111_PARAMS"] == {"cfg_scale": 5}
    assert saved["COMFYUI_BASE_URL"] == "http://comfy.test"
    assert request.app.state.config.IMAGE_GENERATION_MODEL == "modelB.safetensors"
    assert backend.gets[0]["url"] == "http://forge.test/sdapi/v1/options"
    assert backend.gets[0]["timeout"] == 120
    (post,) = backend.posts
    assert post["url"] == "http://forge.test/sdapi/v1/options"
    assert post["json"] == {"sd_model_checkpoint": "modelB.safetensors"}
    assert post["timeout"] == 120
    assert backend.on_loop == [False, False]


def test_saving_settings_leaves_a_checkpoint_that_is_already_loaded(backend):
    backend.get_response = loaded()

    save_settings(make_request(), IMAGE_GENERATION_MODEL="loaded.safetensors")

    assert len(backend.gets) == 1
    assert backend.posts == []


def test_saving_settings_succeeds_while_the_backend_is_down(backend):
    backend.get_response = ConnectionError("connection refused")

    saved = save_settings(make_request())

    assert saved["IMAGE_GENERATION_MODEL"] == "modelB.safetensors"
    assert backend.posts == []


def test_saving_settings_for_another_engine_asks_no_backend(backend):
    saved = save_settings(
        make_request(), IMAGE_GENERATION_ENGINE="openai", IMAGE_GENERATION_MODEL="m"
    )

    assert saved["IMAGE_GENERATION_ENGINE"] == "openai"
    assert backend.gets == [] and backend.posts == []


def test_saving_settings_still_rejects_a_malformed_size(backend):
    backend.get_response = loaded()
    backend.post_response = FakeResponse(body={})

    with pytest.raises(images.HTTPException) as failure:
        save_settings(make_request(), IMAGE_SIZE="large")

    assert failure.value.status_code == 400


def verify(request):
    return asyncio.run(images.verify_url(request, user=ADMIN))


def test_verifying_the_a1111_url_asks_off_the_event_loop(backend):
    backend.get_response = loaded()

    assert verify(make_request()) is True
    assert backend.gets == [
        {
            "url": "http://forge.test/sdapi/v1/options",
            "headers": {"authorization": ""},
            "timeout": 120,
        }
    ]
    assert backend.on_loop == [False]


@pytest.mark.parametrize(
    "answer", [FakeResponse(503, PROXY_BUSY), ConnectionError("connection refused")]
)
def test_verifying_an_a1111_url_that_fails_is_reported(backend, answer):
    backend.get_response = answer
    request = make_request()

    with pytest.raises(images.HTTPException) as failure:
        verify(request)

    assert failure.value.status_code == 400
    assert failure.value.detail == images.ERROR_MESSAGES.INVALID_URL
    assert request.app.state.config.ENABLE_IMAGE_GENERATION is True


def test_verifying_the_comfyui_url_asks_off_the_event_loop(backend):
    backend.get_response = FakeResponse(body={})
    request = make_request(
        IMAGE_GENERATION_ENGINE="comfyui",
        COMFYUI_BASE_URL="http://comfy.test",
        COMFYUI_API_KEY="k",
    )

    assert verify(request) is True
    assert backend.gets[0]["url"] == "http://comfy.test/object_info"
    assert backend.gets[0]["headers"] == {"Authorization": "Bearer k"}
    assert backend.on_loop == [False]


def test_verifying_a_comfyui_url_that_fails_is_reported(backend):
    backend.get_response = FakeResponse(500, None)
    request = make_request(
        IMAGE_GENERATION_ENGINE="comfyui",
        COMFYUI_BASE_URL="http://comfy.test",
        COMFYUI_API_KEY="",
    )

    with pytest.raises(images.HTTPException) as failure:
        verify(request)

    assert failure.value.status_code == 400
    assert backend.gets[0]["headers"] is None


def test_verifying_an_engine_without_a_url_check_asks_nothing(backend):
    assert verify(make_request(IMAGE_GENERATION_ENGINE="openai")) is True
    assert backend.gets == []


# --- who may generate ----------------------------------------------------------


def test_generate_endpoint_asks_for_the_permission_of_a_non_admin(backend, monkeypatch):
    asked = []

    def fake_has_permission(user_id, permission, defaults):
        asked.append((user_id, permission))
        return user_id == "allowed"

    monkeypatch.setattr(images, "has_permission", fake_has_permission)
    form = regeneration_form(model="modelA.safetensors")

    with pytest.raises(images.HTTPException) as failure:
        asyncio.run(
            images.generate_images(
                make_request(), form, user=SimpleNamespace(id="refused", role="user")
            )
        )
    assert failure.value.status_code == 403
    assert backend.posts == []

    result = asyncio.run(
        images.generate_images(
            make_request(), form, user=SimpleNamespace(id="allowed", role="user")
        )
    )
    assert result == [{"url": "/api/v1/files/f1/content"}]
    assert asked == [
        ("refused", "features.image_generation"),
        ("allowed", "features.image_generation"),
    ]


# --- the model list the chat picker and the admin page read --------------------


def test_a1111_model_list_names_each_checkpoint(backend):
    backend.get_response = FakeResponse(
        body=[
            {"title": "modelA.safetensors [abc123]", "model_name": "modelA"},
            {"title": "modelB.safetensors [def456]", "model_name": "modelB"},
        ]
    )

    assert images.get_models(make_request(), user=ADMIN) == [
        {"id": "modelA.safetensors [abc123]", "name": "modelA"},
        {"id": "modelB.safetensors [def456]", "name": "modelB"},
    ]
    assert backend.gets == [
        {
            "url": "http://forge.test/sdapi/v1/sd-models",
            "headers": {"authorization": ""},
            "timeout": 120,
        }
    ]


@pytest.mark.parametrize(
    "answer", [FakeResponse(503, PROXY_BUSY), ConnectionError("connection refused")]
)
def test_a1111_model_list_failure_is_reported_and_leaves_the_feature_on(
    backend, answer
):
    backend.get_response = answer
    request = make_request()

    with pytest.raises(images.HTTPException) as failure:
        images.get_models(request, user=ADMIN)

    assert failure.value.status_code == 400
    assert failure.value.detail.startswith("[ERROR: ")
    # A backend that is still starting must not switch image generation off.
    assert request.app.state.config.ENABLE_IMAGE_GENERATION is True


def test_openai_model_list_is_fixed_and_asks_no_backend(backend):
    models = images.get_models(
        make_request(IMAGE_GENERATION_ENGINE="openai"), user=ADMIN
    )

    assert [model["id"] for model in models][:2] == ["dall-e-2", "dall-e-3"]
    assert backend.gets == []


# --- storing a generated picture ------------------------------------------------


@pytest.fixture
def storage(monkeypatch):
    """Stand in for the files router and the chat-file link table."""
    calls = SimpleNamespace(uploads=[], links=[])

    def fake_upload_file_handler(request, file, metadata, process, user):
        calls.uploads.append(
            SimpleNamespace(
                filename=file.filename,
                content_type=file.headers["content-type"],
                data=file.file.read(),
                metadata=metadata,
                process=process,
            )
        )
        return SimpleNamespace(id="f9")

    def fake_insert_chat_files(**kwargs):
        calls.links.append(kwargs)

    monkeypatch.setattr(images, "upload_file_handler", fake_upload_file_handler)
    monkeypatch.setattr(images.Chats, "insert_chat_files", fake_insert_chat_files)
    return calls


def storing_request():
    request = make_request()
    request.app.url_path_for = lambda name, **params: f"/{name}/{params['id']}"
    return request


def test_upload_stores_the_picture_unprocessed_under_its_type(storage):
    file_item, url = images.upload_image(
        storing_request(), b"png-bytes", "image/png", {"prompt": "a red door"}, ADMIN
    )

    assert file_item.id == "f9"
    assert url == "/get_file_content_by_id/f9"
    (upload,) = storage.uploads
    assert upload.filename == "generated-image.png"
    assert upload.content_type == "image/png"
    assert upload.data == b"png-bytes"
    assert upload.metadata == {"prompt": "a red door"}
    assert upload.process is False
    assert storage.links == []


def test_upload_links_the_picture_to_its_chat_message(storage):
    images.upload_image(
        storing_request(),
        b"png-bytes",
        "image/png",
        {"chat_id": "c1", "message_id": "m1"},
        ADMIN,
    )

    assert storage.links == [
        {
            "chat_id": "c1",
            "message_id": "m1",
            "file_ids": ["f9"],
            "user_id": "u1",
            "db": None,
        }
    ]


def test_upload_does_not_link_without_both_ids(storage):
    images.upload_image(
        storing_request(), b"png-bytes", "image/png", {"chat_id": "c1"}, ADMIN
    )

    assert storage.links == []


# --- what a generation writes to the container log ------------------------------


def test_a_successful_generation_logs_nothing_at_the_default_level(
    backend, stored_chat, caplog
):
    stored_chat(
        {"m1": {"files": [{"type": "image", "prompt": "a red door, oil painting"}]}}
    )
    form = regeneration_form(chat_id="c1", message_id="m1", model="modelA.safetensors")

    with caplog.at_level(logging.DEBUG, logger=images.log.name):
        asyncio.run(images.generate_images(make_request(), form, user=ADMIN))

    ours = [record for record in caplog.records if record.name == images.log.name]
    assert ours, "the debug lines are still there for whoever turns them on"
    assert [record for record in ours if record.levelno >= logging.INFO] == []
