"""Background task prompts must never reach toggleable pipeline filters.

Title, tag, follow-up, image-prompt, query, autocomplete, emoji and MOA requests
embed the last messages of the chat in a prompt the user never typed. The memory
pipeline is opt-in per chat, so those prompts are sent through the pipeline inlet
with an empty filter selection, which the patched get_sorted_filters and the
memory filter's own check both read as "Memory is off".
"""

import inspect
from types import SimpleNamespace

import pytest

from open_webui.routers import pipelines, tasks

USER = SimpleNamespace(id="u1", email="alex@example.com", name="Alex", role="admin")


def task_payload():
    return {
        "model": "task-model",
        "messages": [{"role": "user", "content": "### Task:\nWrite a title."}],
        "stream": False,
        "metadata": {"task": "title_generation", "chat_id": "c1"},
    }


@pytest.mark.anyio
async def test_inlet_sees_an_empty_selection_and_the_key_is_removed(monkeypatch):
    seen = []

    async def fake_inlet(request, payload, user, models):
        seen.append(dict(payload))
        return payload

    monkeypatch.setattr(tasks, "process_pipeline_inlet_filter", fake_inlet)

    result = await tasks.run_task_inlet(None, task_payload(), USER, {})

    assert seen[0]["filter_ids"] == []
    assert result == task_payload()


@pytest.mark.anyio
async def test_key_is_removed_from_the_dict_a_filter_returns(monkeypatch):
    async def fake_inlet(request, payload, user, models):
        # A real pipeline filter answers with a new body, which still has the key.
        return {**payload, "messages": payload["messages"] + [{"role": "system", "content": "x"}]}

    monkeypatch.setattr(tasks, "process_pipeline_inlet_filter", fake_inlet)

    result = await tasks.run_task_inlet(None, task_payload(), USER, {})

    assert "filter_ids" not in result
    assert result["model"] == "task-model"
    assert len(result["messages"]) == 2


@pytest.mark.anyio
async def test_a_selection_sent_by_the_caller_is_overridden(monkeypatch):
    seen = []

    async def fake_inlet(request, payload, user, models):
        seen.append(payload["filter_ids"])
        return payload

    monkeypatch.setattr(tasks, "process_pipeline_inlet_filter", fake_inlet)

    payload = {**task_payload(), "filter_ids": ["persistent_memory_filter"]}
    result = await tasks.run_task_inlet(None, payload, USER, {})

    assert seen == [[]]
    assert "filter_ids" not in result


@pytest.mark.anyio
async def test_the_real_inlet_passes_the_empty_selection_to_get_sorted_filters(monkeypatch):
    """End to end through the image's patched routers/pipelines.py.

    The patch runs a toggleable filter only when the selection is a list that names
    it. Until 2026-12-25 it ran everything for None, and an image built before then
    still does, so what must be proved is that it receives [] here.
    """
    seen = []

    def fake_get_sorted_filters(model_id, models, filter_ids="not passed"):
        seen.append(filter_ids)
        return []

    monkeypatch.setattr(pipelines, "get_sorted_filters", fake_get_sorted_filters)

    models = {"task-model": {"id": "task-model"}}
    result = await tasks.run_task_inlet(None, task_payload(), USER, models)

    assert seen == [[]]
    assert result == task_payload()


def test_every_task_endpoint_goes_through_the_helper():
    """A new task endpoint must not call the pipeline inlet directly."""
    source = inspect.getsource(tasks)
    assert source.count("await process_pipeline_inlet_filter(") == 1
    assert source.count("await run_task_inlet(request, payload, user, models)") == 8
