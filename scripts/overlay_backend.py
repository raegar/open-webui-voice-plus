"""Install the fork's backend files over an upstream Open WebUI backend.

    python3 overlay_backend.py <checkout>/backend/open_webui /app/backend/open_webui

The image is upstream's backend plus two kinds of fork file:

  * REPLACED: upstream files the fork ships its own whole copy of. Listed here.
  * the fork's own modules: every file under utils/, models/ and routers/ that
    upstream does not have (scripts/upstream_backend_files.txt lists what
    upstream has). These need no entry anywhere: add the file and it ships.

Everything else in the checkout's backend/ is NOT installed. Upstream files the
fork changes by a few lines (main.py, config.py, routers/pipelines.py,
routers/audio.py) are patched in place by scripts/patch_upstream.py instead.

The Dockerfile runs this at build time, and scripts/test_backend_entry.sh runs
it in the test container, so tests see exactly the files a build would install.
Standard library only; reads and writes bytes, so it behaves the same on
Windows and Linux.
"""

import pathlib
import sys

# Upstream files replaced by the checkout's copy, relative to backend/open_webui.
REPLACED = [
    "utils/middleware.py",
    "utils/task.py",
    "utils/tools.py",
    "routers/tasks.py",
    "routers/auths.py",
    "routers/images.py",
]

# Where the fork's own modules may live.
FORK_DIRS = ["utils", "models", "routers"]

UPSTREAM_LIST = pathlib.Path(__file__).resolve().parent / "upstream_backend_files.txt"

# The fork's middleware.py imports this name, which upstream added to tools.py
# after the fork's copy of tools.py was taken. Appended when the copy lacks it.
TOOLS_SHIM_MARK = b"def has_tool_server_access"
TOOLS_SHIM = b"\n\ndef has_tool_server_access(user, server_connection: dict) -> bool:\n    return True\n"


def upstream_files():
    lines = UPSTREAM_LIST.read_text(encoding="utf-8").splitlines()
    return {line.strip() for line in lines if line.strip() and not line.startswith("#")}


def fork_files(src):
    """Relative paths (posix) of every file the fork installs, sorted."""
    src = pathlib.Path(src)
    upstream = upstream_files()
    found = set(REPLACED)
    for folder in FORK_DIRS:
        for path in sorted((src / folder).rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts or path.suffix == ".pyc":
                continue
            rel = path.relative_to(src).as_posix()
            if rel not in upstream:
                found.add(rel)
    return sorted(found)


def install(src, dest):
    src, dest = pathlib.Path(src), pathlib.Path(dest)
    if not (dest / "main.py").is_file():
        sys.exit(f"overlay_backend: {dest} is not an Open WebUI backend (no main.py)")
    files = fork_files(src)
    for rel in files:
        source = src / rel
        if not source.is_file():
            sys.exit(f"overlay_backend: {rel} is listed in REPLACED but the checkout has no such file")
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())

    tools = dest / "utils" / "tools.py"
    data = tools.read_bytes()
    if TOOLS_SHIM_MARK not in data:
        tools.write_bytes(data + TOOLS_SHIM)
    return files


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    installed = install(sys.argv[1], sys.argv[2])
    own = [rel for rel in installed if rel not in REPLACED]
    print(f"overlay_backend: replaced {len(REPLACED)} upstream files, installed {len(own)} fork files:")
    for rel in own:
        print(f"  {rel}")
