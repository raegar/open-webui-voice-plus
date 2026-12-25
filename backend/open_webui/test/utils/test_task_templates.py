"""Task prompt templates: the {{IMAGE_MODEL}} and {{MESSAGES...}} variables.

A custom image-prompt template can ask what image model the prompt is for. The
chat has its own model picker, so the variable must name that pick, and fall
back to the admin default only when the chat has none.

utils/task.py is upstream's file plus that one variable. It was once an older
copy that did not know the "|middletruncate:500" content filters, so a template
using one was sent to the task model with the placeholder still in it.
"""

from types import SimpleNamespace

import pytest

from open_webui.routers import tasks
from open_webui.utils.task import image_prompt_generation_template, replace_messages_variable

MESSAGES = [
    {"role": "user", "content": "Hello Sam"},
    {"role": "assistant", "content": "Hello Alex"},
    {"role": "user", "content": "a cat on a wall"},
]


def test_image_model_variable_is_filled():
    result = image_prompt_generation_template(
        "Model: {{IMAGE_MODEL}}\n{{prompt}}", MESSAGES, None, "modelA"
    )

    assert "Model: modelA" in result
    assert "a cat on a wall" in result


def test_image_model_variable_is_removed_when_no_model_is_known():
    result = image_prompt_generation_template("Model: [{{IMAGE_MODEL}}]\n{{prompt}}", MESSAGES)

    assert "Model: []" in result
    assert "{{IMAGE_MODEL}}" not in result


def test_a_template_without_the_variable_ignores_the_model():
    template = "Describe: {{prompt}}"

    assert image_prompt_generation_template(
        template, MESSAGES, None, "modelA"
    ) == image_prompt_generation_template(template, MESSAGES)


def _request(default_model):
    config = SimpleNamespace(
        TASK_MODEL="",
        TASK_MODEL_EXTERNAL="",
        IMAGE_PROMPT_GENERATION_PROMPT_TEMPLATE="Model: [{{IMAGE_MODEL}}]\n{{prompt}}",
        IMAGE_GENERATION_MODEL=default_model,
    )
    app = SimpleNamespace(state=SimpleNamespace(MODELS={"m": {"id": "m"}}, config=config))
    return SimpleNamespace(state=SimpleNamespace(), app=app)


async def _rendered_prompt(monkeypatch, default_model, form_extra):
    """The prompt the image-prompt endpoint would send to the task model."""
    sent = []

    async def fake_inlet(request, payload, user, models):
        return payload

    async def fake_completion(request, form_data, user):
        sent.append(form_data)
        return {"choices": []}

    monkeypatch.setattr(tasks, "process_pipeline_inlet_filter", fake_inlet)
    monkeypatch.setattr(tasks, "generate_chat_completion", fake_completion)

    user = SimpleNamespace(id="u1", email="alex@example.com", name="Alex", role="admin")
    form_data = {"model": "m", "messages": MESSAGES, "chat_id": "c1", **form_extra}
    await tasks.generate_image_prompt(_request(default_model), form_data, user)

    assert "filter_ids" not in sent[0]
    return sent[0]["messages"][0]["content"]


@pytest.mark.anyio
async def test_endpoint_names_the_model_picked_in_the_chat(monkeypatch):
    prompt = await _rendered_prompt(monkeypatch, "default-model", {"image_model": "picked-model"})

    assert "Model: [picked-model]" in prompt


@pytest.mark.anyio
async def test_endpoint_falls_back_to_the_admin_default(monkeypatch):
    assert "Model: [default-model]" in await _rendered_prompt(monkeypatch, "default-model", {})
    assert "Model: [default-model]" in await _rendered_prompt(
        monkeypatch, "default-model", {"image_model": ""}
    )
    assert "Model: []" in await _rendered_prompt(monkeypatch, None, {})


def test_messages_variants_without_a_filter():
    assert replace_messages_variable("{{MESSAGES}}", MESSAGES) == (
        "USER: Hello Sam\nASSISTANT: Hello Alex\nUSER: a cat on a wall"
    )
    assert replace_messages_variable("[{{MESSAGES:START:1}}]", MESSAGES) == "[USER: Hello Sam]"
    assert replace_messages_variable("[{{MESSAGES:END:2}}]", MESSAGES) == (
        "[ASSISTANT: Hello Alex\nUSER: a cat on a wall]"
    )
    assert replace_messages_variable("{{MESSAGES:MIDDLETRUNCATE:2}}", MESSAGES) == (
        "USER: Hello Sam\nUSER: a cat on a wall"
    )
    # Fewer messages than asked for: all of them.
    assert replace_messages_variable("{{MESSAGES:END:6}}", MESSAGES) == replace_messages_variable(
        "{{MESSAGES}}", MESSAGES
    )
    assert replace_messages_variable("[{{MESSAGES:END:6}}]", None) == "[]"


def test_content_filters_shorten_each_message():
    assert replace_messages_variable("{{MESSAGES:END:2|middletruncate:6}}", MESSAGES) == (
        "ASSISTANT: Hel...lex\nUSER: a c...all"
    )
    assert replace_messages_variable("{{MESSAGES:END:1|start:5}}", MESSAGES) == "USER: a cat"
    assert replace_messages_variable("{{MESSAGES:START:1|end:3}}", MESSAGES) == "USER: Sam"
    assert replace_messages_variable("{{MESSAGES|start:5}}", MESSAGES) == (
        "USER: Hello\nASSISTANT: Hello\nUSER: a cat"
    )
    # The caller's messages are not shortened in place.
    assert MESSAGES[2]["content"] == "a cat on a wall"


def test_an_unknown_filter_leaves_the_content_alone():
    assert replace_messages_variable("{{MESSAGES:END:1|shout:5}}", MESSAGES) == "USER: a cat on a wall"


def test_image_prompt_template_accepts_a_filter_and_the_model_together():
    result = image_prompt_generation_template(
        "m={{IMAGE_MODEL}} {{MESSAGES:END:1|start:5}}", MESSAGES, None, "modelA"
    )

    assert result == "m=modelA USER: a cat"
