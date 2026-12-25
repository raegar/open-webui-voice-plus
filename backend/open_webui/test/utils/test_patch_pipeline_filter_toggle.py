"""The build-time patch that makes pipeline filters follow the chat's Memory toggle.

Memory recording is opt-in per chat. Upstream sends every chat to every pipeline
filter, so the image build runs scripts/patch_pipeline_filter_toggle.py over
upstream's routers/pipelines.py. These tests run that script, exactly as the build
does, on upstream's own file, load the result and call the patched inlet and outlet
with the HTTP session faked: what is asserted is which filters a request is sent to.

Nothing here talks to a pipelines server or reads the app database.
"""

import importlib.util
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import aiohttp
import pytest

CALL = "sorted_filters = get_sorted_filters(model_id, models)"
MARK = "# --- open-webui-voice-plus: filter toggles for pipeline filters"

USER = SimpleNamespace(id="u1", email="alex@example.com", name="Alex", role="admin")
SERVER = "http://pipelines.test:9099"
REQUEST = SimpleNamespace(
    app=SimpleNamespace(
        state=SimpleNamespace(
            config=SimpleNamespace(OPENAI_API_BASE_URLS=[SERVER], OPENAI_API_KEYS=["test-only"])
        )
    )
)


def filter_model(id, priority):
    return {
        "id": id,
        "urlIdx": 0,
        "pipeline": {"type": "filter", "pipelines": ["*"], "priority": priority},
    }


# "memory" is the toggleable filter (the Memory switch); "always" has no switch.
MODELS = {
    "chat-model": {"id": "chat-model", "urlIdx": 0},
    "memory": filter_model("memory", 0),
    "always": filter_model("always", 1),
}


def script_path() -> Path:
    name = "patch_pipeline_filter_toggle.py"
    # scripts/test_backend.sh mounts the checkout's scripts here.
    candidates = [Path("/src/scripts") / name]
    # Run straight from a checkout: backend/open_webui/test/utils/ is four levels down.
    parents = Path(__file__).resolve().parents
    if len(parents) > 4:
        candidates.append(parents[4] / "scripts" / name)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    pytest.fail(f"scripts/{name} is not where the tests can read it")


def unpatched(text: str) -> str:
    """A patched pipelines.py with the patch taken out again: the appended block cut
    off and the two calls put back as upstream wrote them."""
    text = text.split(MARK)[0].rstrip("\n") + "\n"
    text = re.sub(
        r"^(\s*sorted_filters = get_sorted_filters\(model_id, models), [^\n]*\)$",
        r"\1)",
        text,
        flags=re.M,
    )
    assert text.count(CALL) == 2, "could not recover upstream's pipelines.py"
    assert "_is_toggleable_pipeline" not in text and "filter_ids" not in text
    return text


def upstream_source() -> str:
    """Upstream's routers/pipelines.py, as the image build finds it.

    The image these tests run in holds the file already patched, by whichever
    version of the script built it.
    """
    import open_webui.routers.pipelines as installed

    return unpatched(Path(installed.__file__).read_bytes().decode("utf-8"))


def checkout_copy() -> Path:
    name = "pipelines.py"
    # scripts/test_backend.sh mounts the checkout's backend here.
    candidates = [Path("/src/backend/open_webui/routers") / name]
    parents = Path(__file__).resolve().parents
    if len(parents) > 2:
        candidates.append(parents[2] / "routers" / name)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    pytest.fail("the checkout's routers/pipelines.py is not where the tests can read it")


def run_script(target: Path):
    return subprocess.run(
        [sys.executable, "-B", str(script_path()), str(target)], capture_output=True, text=True
    )


@pytest.fixture
def patched(tmp_path, monkeypatch):
    """Upstream's module after the script has run on it, with every POST recorded
    in `patched.sent` instead of sent, and the models table faked."""
    from open_webui.models.models import ModelMeta, Models

    target = tmp_path / "patched_pipelines.py"
    target.write_bytes(upstream_source().encode("utf-8"))
    result = run_script(target)
    assert result.returncode == 0, result.stderr

    spec = importlib.util.spec_from_file_location("patched_pipelines", target)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    sent = []

    class FakeResponse:
        content_type = "application/json"
        status = 200

        def __init__(self, body):
            self.body = body

        def raise_for_status(self):
            pass

        async def json(self):
            return self.body

        async def __aenter__(self):
            return self

        async def __aexit__(self, *error):
            return False

    class FakeSession:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *error):
            return False

        def post(self, url, headers=None, json=None, ssl=None):
            sent.append((url, json["body"]))
            # A filter answers with the body, which becomes the payload.
            return FakeResponse(json["body"])

    monkeypatch.setattr(
        module,
        "aiohttp",
        SimpleNamespace(
            ClientSession=FakeSession, ClientResponseError=aiohttp.ClientResponseError
        ),
    )

    rows = {
        "memory": SimpleNamespace(meta=ModelMeta(toggle=True)),
        "always": SimpleNamespace(meta=ModelMeta()),
    }
    monkeypatch.setattr(Models, "get_model_by_id", lambda id: rows.get(id))

    module.sent = sent
    return module


def chat(**extra):
    return {
        "model": "chat-model",
        "messages": [{"role": "user", "content": "Sam hides the key"}],
        **extra,
    }


def reached(patched, stage):
    """The filters the recorded requests went to, in order."""
    urls = [url for url, _ in patched.sent]
    assert all(url.startswith(f"{SERVER}/") and url.endswith(f"/filter/{stage}") for url in urls)
    return [url[len(SERVER) + 1 :].split("/")[0] for url in urls]


# --- The Memory toggle ---------------------------------------------------------------


@pytest.mark.anyio
async def test_memory_switched_on_sends_the_chat_to_the_memory_filter(patched):
    payload = chat(filter_ids=["memory"])
    result = await patched.process_pipeline_inlet_filter(REQUEST, payload, USER, MODELS)

    assert reached(patched, "inlet") == ["memory", "always"]
    # The filter is sent the message itself, and the selection it checks for itself.
    body = patched.sent[0][1]
    assert body["messages"][0]["content"] == "Sam hides the key"
    assert body["filter_ids"] == ["memory"]
    assert result == payload


@pytest.mark.anyio
async def test_memory_switched_off_sends_nothing_to_the_memory_filter(patched):
    await patched.process_pipeline_inlet_filter(REQUEST, chat(filter_ids=[]), USER, MODELS)
    assert reached(patched, "inlet") == ["always"]


@pytest.mark.anyio
async def test_another_switch_does_not_turn_memory_on(patched):
    await patched.process_pipeline_inlet_filter(
        REQUEST, chat(filter_ids=["some_function_filter"]), USER, MODELS
    )
    assert reached(patched, "inlet") == ["always"]


@pytest.mark.anyio
async def test_the_reply_is_recorded_only_with_memory_switched_on(patched):
    await patched.process_pipeline_outlet_filter(
        REQUEST, chat(filter_ids=["memory"]), USER, MODELS
    )
    assert reached(patched, "outlet") == ["memory", "always"]

    patched.sent.clear()
    await patched.process_pipeline_outlet_filter(REQUEST, chat(filter_ids=[]), USER, MODELS)
    assert reached(patched, "outlet") == ["always"]


# --- No selection at all ---------------------------------------------------------------
# Recording is opt-in, so a request that names no filters has switched nothing on.


@pytest.mark.anyio
@pytest.mark.parametrize("stage", ["inlet", "outlet"])
@pytest.mark.parametrize(
    "extra",
    [
        {},
        {"filter_ids": None},
        # Not a list of ids: "memory" must not be found inside a string.
        {"filter_ids": "memory"},
        {"filter_ids": {"memory": True}},
        {"metadata": {"chat_id": "c1"}},
    ],
    ids=["missing", "null", "a string", "an object", "metadata only"],
)
async def test_a_request_with_no_selection_never_reaches_the_memory_filter(patched, stage, extra):
    process = getattr(patched, f"process_pipeline_{stage}_filter")
    await process(REQUEST, chat(**extra), USER, MODELS)
    assert reached(patched, stage) == ["always"]


def task_prompt():
    # What routers/tasks.py builds for a title: the chat's text inside a prompt the
    # user never typed, marked as a task, with no filter selection.
    return {
        "model": "chat-model",
        "messages": [{"role": "user", "content": "### Task:\nWrite a title.\nSam hides the key"}],
        "stream": False,
        "metadata": {"task": "title_generation", "chat_id": "c1"},
    }


@pytest.mark.anyio
async def test_a_task_prompt_never_reaches_the_memory_filter(patched):
    await patched.process_pipeline_inlet_filter(REQUEST, task_prompt(), USER, MODELS)
    assert reached(patched, "inlet") == ["always"]


@pytest.mark.anyio
async def test_the_task_helper_and_the_patch_agree(patched, monkeypatch):
    """routers/tasks.py sends its own empty selection; with the patched inlet behind
    it, a task prompt still goes to the filter that has no switch, and only there."""
    from open_webui.routers import tasks

    monkeypatch.setattr(tasks, "process_pipeline_inlet_filter", patched.process_pipeline_inlet_filter)
    result = await tasks.run_task_inlet(REQUEST, task_prompt(), USER, MODELS)

    assert reached(patched, "inlet") == ["always"]
    assert result == task_prompt()


def test_filters_are_chosen_the_same_way_for_a_caller_that_passes_no_selection(patched):
    def chosen(*selection):
        return [f["id"] for f in patched.get_sorted_filters("chat-model", MODELS, *selection)]

    assert chosen() == ["always"]
    assert chosen(None) == ["always"]
    assert chosen([]) == ["always"]
    assert chosen(["memory"]) == ["memory", "always"]
    assert chosen(("memory",)) == ["memory", "always"]
    assert chosen({"memory"}) == ["memory", "always"]


# --- What counts as toggleable ---------------------------------------------------------


def test_only_a_model_row_marked_toggle_is_toggleable(patched, monkeypatch):
    from open_webui.models.models import ModelMeta, Models

    rows = {
        "on": SimpleNamespace(meta=ModelMeta(toggle=True)),
        "off": SimpleNamespace(meta=ModelMeta(toggle=False)),
        "unmarked": SimpleNamespace(meta=ModelMeta()),
        "no-meta": SimpleNamespace(meta=None),
    }
    monkeypatch.setattr(Models, "get_model_by_id", lambda id: rows.get(id))

    assert patched._is_toggleable_pipeline("on") is True
    for id in ("off", "unmarked", "no-meta", "no-such-row"):
        assert patched._is_toggleable_pipeline(id) is False, id


# --- The script itself -----------------------------------------------------------------


def test_the_patched_file_keeps_what_the_image_check_looks_for(tmp_path):
    target = tmp_path / "pipelines.py"
    target.write_bytes(upstream_source().encode("utf-8"))
    assert run_script(target).returncode == 0

    data = target.read_bytes()
    text = data.decode("utf-8")
    # scripts/patch_upstream.py and scripts/check_image.py look for this name.
    assert "_is_toggleable_pipeline" in text
    assert CALL not in text
    # Upstream's file has LF line endings and the patch must not change them.
    assert b"\r" not in data
    assert text.startswith(upstream_source().split(CALL)[0])
    compile(text, str(target), "exec")


@pytest.mark.parametrize("calls", [0, 1, 3])
def test_an_unexpected_layout_is_refused_and_the_file_left_alone(tmp_path, calls):
    # Upstream calls get_sorted_filters twice (inlet and outlet). Any other number
    # means the layout has moved, and a silent half-patch would record again.
    source = "def get_sorted_filters(model_id, models):\n    return []\n\n" + "".join(
        f"def stage_{n}(model_id, models, payload):\n    {CALL}\n    return sorted_filters\n\n"
        for n in range(calls)
    )
    target = tmp_path / "pipelines.py"
    target.write_bytes(source.encode("utf-8"))

    result = run_script(target)

    assert result.returncode != 0
    assert "expected 2 calls" in result.stderr
    assert target.read_bytes() == source.encode("utf-8")


def test_a_second_run_is_refused(tmp_path):
    target = tmp_path / "pipelines.py"
    target.write_bytes(upstream_source().encode("utf-8"))
    assert run_script(target).returncode == 0
    once = target.read_bytes()

    assert run_script(target).returncode != 0
    assert target.read_bytes() == once


def test_the_checkouts_own_copy_is_what_the_script_writes(tmp_path):
    """backend/open_webui/routers/pipelines.py in the repository is not installed in
    the image (upstream's file is patched instead). It is kept as the script's output
    over the fork's base, so there is one implementation of the toggle, and a
    backend run straight from the checkout honours the Memory switch the same way."""
    committed = checkout_copy().read_bytes()
    assert b"\r" not in committed

    target = tmp_path / "pipelines.py"
    target.write_bytes(unpatched(committed.decode("utf-8")).encode("utf-8"))
    assert run_script(target).returncode == 0

    assert target.read_bytes() == committed
