"""Apply the fork's edits to the upstream files the image keeps.

    python3 patch_upstream.py /app/backend/open_webui

Run at image build time, after scripts/overlay_backend.py. It edits upstream's
own main.py and config.py (so the image keeps every upstream fix in them) and
runs the two single-file patch scripts for routers/pipelines.py and
routers/audio.py.

Every edit names one whole anchor line that must occur exactly once. If
upstream's layout has moved, the script stops and the build fails; nothing is
half-patched. To register a new router, add one line to ROUTERS.

Reads and writes bytes, so the result is the same on Windows and Linux.
"""

import ast
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent

# The fork's routers: (module in open_webui/routers, URL prefix, tag).
# They are imported and registered in this order, right after upstream's images router.
ROUTERS = [
    ("videos", "/api/v1/videos", "videos"),
    ("privacy", "/api/v1/privacy", "privacy"),
    ("game_master", "/api/v1/gm", "game-master"),
    ("memory_browser", "/api/v1/memory-browser", "memory-browser"),
    ("incoming_messages", "/api/v1/incoming-messages", "incoming-messages"),
]
# Scheduled jobs is registered apart from the others, before upstream's tasks router.
SCHEDULED_JOBS = ("scheduled_jobs", "/api/v1/scheduled-jobs", "scheduled-jobs")

VIDEO_CONFIG = [
    "ENABLE_VIDEO_GENERATION",
    "COMFYUI_VIDEO_BASE_URL",
    "COMFYUI_VIDEO_API_KEY",
    "COMFYUI_VIDEO_TIMEOUT",
]

# Single-file patch scripts, each asserting its own anchor: (script, file, text it must leave).
FILE_PATCHES = [
    ("patch_pipeline_filter_toggle.py", "routers/pipelines.py", "_is_toggleable_pipeline"),
    ("patch_empty_recording.py", "routers/audio.py", "The recording was empty"),
]

PATCHED_MARK = "REPLACE_EMDASH_WITH_SEMICOLON"


def include(module, prefix, tag):
    return f"app.include_router({module}.router, prefix='{prefix}', tags=['{tag}'])"


class Patcher:
    def __init__(self, path):
        self.path = path
        data = path.read_bytes()
        if b"\r\n" in data:
            sys.exit(f"{path.name}: unexpected CRLF line endings in the upstream file")
        text = data.decode("utf-8")
        if PATCHED_MARK in text:
            sys.exit(f"{path.name}: already patched ({PATCHED_MARK} is present); run this on upstream's file")
        self.lines = text.split("\n")

    def _one(self, hits, what):
        if len(hits) != 1:
            sys.exit(f"{self.path.name}: expected exactly 1 line {what}, found {len(hits)}")
        return hits[0]

    def _find(self, anchor):
        return self._one([i for i, line in enumerate(self.lines) if line == anchor], repr(anchor))

    def after(self, anchor, new_lines):
        i = self._find(anchor)
        self.lines[i + 1 : i + 1] = new_lines

    def before(self, anchor, new_lines):
        i = self._find(anchor)
        self.lines[i:i] = new_lines

    def before_prefix(self, prefix, new_lines):
        hits = [i for i, line in enumerate(self.lines) if line.startswith(prefix)]
        i = self._one(hits, f"starting {prefix!r}")
        self.lines[i:i] = new_lines

    def save(self):
        text = "\n".join(self.lines)
        ast.parse(text, str(self.path))
        self.path.write_bytes(text.encode("utf-8"))


def patch_main(path):
    main = Patcher(path)
    # The em-dash setting: imported from config and put on app.state.
    main.after("    RESPONSE_WATERMARK,", ["    REPLACE_EMDASH_WITH_SEMICOLON,"])
    main.after(
        "app.state.config.RESPONSE_WATERMARK = RESPONSE_WATERMARK",
        ["app.state.config.REPLACE_EMDASH_WITH_SEMICOLON = REPLACE_EMDASH_WITH_SEMICOLON"],
    )
    # The fork's routers.
    main.after("    images,", [f"    {module}," for module, _, _ in ROUTERS])
    main.after(include("images", "/api/v1/images", "images"), [include(*router) for router in ROUTERS])
    # Video generation settings, and the flag the frontend reads from /api/config.
    main.after("    IMAGE_STEPS,", [f"    {name}," for name in VIDEO_CONFIG])
    main.after(
        "app.state.config.COMFYUI_WORKFLOW_NODES = COMFYUI_WORKFLOW_NODES",
        [f"app.state.config.{name} = {name}" for name in VIDEO_CONFIG],
    )
    main.after(
        "                    'enable_image_generation': app.state.config.ENABLE_IMAGE_GENERATION,",
        ["                    'enable_video_generation': app.state.config.ENABLE_VIDEO_GENERATION,"],
    )
    # Scheduled jobs: the router, and the once-a-minute loop started from the lifespan hook.
    main.after("from open_webui.routers import (", [f"    {SCHEDULED_JOBS[0]},"])
    main.before(include("tasks", "/api/v1/tasks", "tasks"), [include(*SCHEDULED_JOBS)])
    main.after(
        "    asyncio.create_task(periodic_usage_pool_cleanup())",
        [
            "    from open_webui.utils.scheduler import scheduler_loop",
            "    asyncio.create_task(scheduler_loop(app))",
        ],
    )
    main.save()


def patch_config(path):
    config = Patcher(path)
    config.before_prefix(
        "RESPONSE_WATERMARK = PersistentConfig",
        [
            "REPLACE_EMDASH_WITH_SEMICOLON = PersistentConfig(",
            '    "REPLACE_EMDASH_WITH_SEMICOLON",',
            '    "ui.replace_emdash_with_semicolon",',
            '    os.environ.get("REPLACE_EMDASH_WITH_SEMICOLON", "False") == "True",',
            ")",
            "",
        ],
    )
    config.before_prefix(
        "ENABLE_IMAGE_GENERATION = PersistentConfig",
        [
            "ENABLE_VIDEO_GENERATION = PersistentConfig(",
            '    "ENABLE_VIDEO_GENERATION",',
            '    "video_generation.enable",',
            '    os.environ.get("ENABLE_VIDEO_GENERATION", "false").lower() == "true",',
            ")",
            "",
            "COMFYUI_VIDEO_BASE_URL = PersistentConfig(",
            '    "COMFYUI_VIDEO_BASE_URL",',
            '    "video_generation.comfyui.base_url",',
            '    os.getenv("COMFYUI_VIDEO_BASE_URL", "http://host.docker.internal:8188"),',
            ")",
            "",
            "COMFYUI_VIDEO_API_KEY = PersistentConfig(",
            '    "COMFYUI_VIDEO_API_KEY",',
            '    "video_generation.comfyui.api_key",',
            '    os.getenv("COMFYUI_VIDEO_API_KEY", ""),',
            ")",
            "",
            "COMFYUI_VIDEO_TIMEOUT = PersistentConfig(",
            '    "COMFYUI_VIDEO_TIMEOUT",',
            '    "video_generation.comfyui.timeout",',
            '    int(os.getenv("COMFYUI_VIDEO_TIMEOUT", "600")),',
            ")",
            "",
        ],
    )
    config.save()


def run_file_patch(script, path, must_contain):
    result = subprocess.run([sys.executable, "-B", str(HERE / script), str(path)])
    if result.returncode != 0:
        sys.exit(f"{script} failed on {path.name}")
    data = path.read_bytes()
    # The single-file scripts write in text mode, which on a Windows host turns
    # every line ending into CRLF. Put LF back so the result matches a Linux build.
    if b"\r\n" in data:
        data = data.replace(b"\r\n", b"\n")
        path.write_bytes(data)
    text = data.decode("utf-8")
    if must_contain not in text:
        sys.exit(f"{script} ran but {path.name} does not contain {must_contain!r}")
    ast.parse(text, str(path))


def main(root):
    root = pathlib.Path(root)
    patch_main(root / "main.py")
    patch_config(root / "config.py")
    for script, rel, must_contain in FILE_PATCHES:
        run_file_patch(script, root / rel, must_contain)
    names = ", ".join(["main.py", "config.py"] + [rel for _, rel, _ in FILE_PATCHES])
    print(f"patch_upstream: patched {names}; {len(ROUTERS) + 1} fork routers registered")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(sys.argv[1])
