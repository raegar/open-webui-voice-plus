"""The fork's middleware.py and routers/tasks.py are laid over a newer upstream image.

middleware.py descends from an older upstream snapshot than the image it runs in,
so an upstream rename can break its imports without any fork change. These tests
import both modules inside the image and pin the names the image's main.py and
utils/chat.py call, plus the rule that fork-only request keys never reach a provider.
"""

import open_webui.routers.tasks as tasks
import open_webui.utils.middleware as mw


def test_overlaid_modules_import_and_expose_what_the_image_calls():
    for name in ("process_chat_payload", "process_chat_response", "apply_params_to_form_data"):
        assert callable(getattr(mw, name)), name
    for name in ("generate_title", "generate_image_prompt", "run_task_inlet"):
        assert callable(getattr(tasks, name)), name


def test_fork_params_are_not_forwarded_to_the_provider():
    form_data = {
        "model": "m",
        "params": {"chat_instructions": "x", "narrate_user_turn": True, "temperature": 0.5},
    }

    result = mw.apply_params_to_form_data(form_data, {})

    assert "params" not in result
    assert "chat_instructions" not in result
    assert "narrate_user_turn" not in result
    assert result["temperature"] == 0.5


def test_internal_request_keys_are_stripped():
    form_data = {
        "model": "m",
        "messages": [{"role": "user", "content": "hello"}],
        "filter_ids": ["persistent_memory_filter"],
        "terminal_id": "t1",
    }

    result = mw.strip_internal_request_keys(form_data)

    assert result == {"model": "m", "messages": [{"role": "user", "content": "hello"}]}


def test_stripping_tolerates_missing_keys():
    assert mw.strip_internal_request_keys({"model": "m"}) == {"model": "m"}


def test_keys_are_stripped_after_both_inlet_stages_have_seen_them():
    """Pipeline and Function filters read filter_ids to know the chat's toggles."""
    import inspect

    source = inspect.getsource(mw.process_chat_payload)
    strip = source.index("strip_internal_request_keys(form_data)")

    assert source.count("strip_internal_request_keys(form_data)") == 1
    assert source.index("process_pipeline_inlet_filter(") < strip
    assert source.index('filter_type="inlet"') < strip


def test_chat_image_prompt_is_told_the_model_picked_in_the_chat():
    """The handler has no unit seam; pin that the pick is handed to the task."""
    import inspect

    source = inspect.getsource(mw.chat_image_generation_handler)

    assert '"image_model": image_model or ""' in source
