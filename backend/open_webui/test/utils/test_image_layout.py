"""The fork's backend files fit the image they are installed into.

Runs the static half of scripts/check_image.py against the test container's
backend, which is the image with this checkout's fork files installed over it:
every patched line is present, every fork file parses, and every import between
fork files and upstream names a module and a name that exist. A fork file that
imports something the image lacks stops the whole app at start, and no other
test would notice, because most of them never import the router or middleware
involved.

Only meaningful inside the container started by scripts/test_backend.sh, so it
is skipped anywhere else. The full check, which also imports the app, runs
during the image build and in scripts/test_image.sh.
"""

import subprocess
import sys
from pathlib import Path

import pytest

CHECK = Path("/src/scripts/check_image.py")
BACKEND = Path("/app/backend/open_webui")


@pytest.mark.skipif(
    not (CHECK.is_file() and (BACKEND / "main.py").is_file()),
    reason="needs the container started by scripts/test_backend.sh",
)
def test_fork_files_fit_the_image():
    result = subprocess.run(
        [sys.executable, "-B", str(CHECK), "--static", str(BACKEND)],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-2000:]
