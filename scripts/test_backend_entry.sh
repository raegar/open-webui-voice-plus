#!/bin/sh
# Runs inside the throwaway container started by scripts/test_backend.sh.
# Installs the checkout's backend files the same way the image build does
# (scripts/overlay_backend.py), then runs pytest. POSIX sh only.
#
# The image's main.py, config.py and other patched upstream files stay as the
# image was built: a change to scripts/patch_upstream.py needs a rebuild.
set -eu

SRC=/src/backend
APP=/app/backend

python3 -B /src/scripts/overlay_backend.py "$SRC/open_webui" "$APP/open_webui" >/dev/null

# Tests run from a scratch copy so pytest never writes into the read-only mount.
rm -rf /tmp/t
mkdir -p /tmp/t
cp -r "$SRC/open_webui/test/utils" /tmp/t/utils
find /tmp/t -name __pycache__ -prune -exec rm -rf {} +
cd /tmp/t/utils

# Arguments naming a test file are taken relative to the tests directory.
exec python -m pytest -q -p no:cacheprovider "$@"
