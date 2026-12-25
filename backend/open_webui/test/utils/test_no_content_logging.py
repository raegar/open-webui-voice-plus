"""Chat text must not be written to the container log by leftover debug lines.

The [IMAGE_GEN_DEBUG] lines logged the last messages of every chat after every
reply, at a level the default configuration prints.
"""

import inspect
import re

import open_webui.utils.middleware as mw


def test_image_debug_logging_is_gone():
    assert "IMAGE_GEN_DEBUG" not in inspect.getsource(mw)


def test_deferred_media_code_logs_no_message_content():
    source = inspect.getsource(mw.background_tasks_handler)
    source += inspect.getsource(mw.chat_image_generation_handler)

    for line in source.splitlines():
        if re.match(r"\s*log\.(info|warning|error)\(", line):
            assert "content" not in line and "prompt" not in line, line
