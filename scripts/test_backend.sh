#!/bin/sh
# Run the fork's backend tests in a throwaway container made from the built image.
#
#   scripts/test_backend.sh                      # every test under backend/open_webui/test/utils
#   scripts/test_backend.sh -k scheduler -x      # extra arguments go to pytest
#   scripts/test_backend.sh test_videos_comfyui.py
#
# The image is upstream Open WebUI plus the fork's backend files. The container
# installs this checkout's version of each fork file over the image's (with
# scripts/overlay_backend.py, as the image build does), so the tests see your
# working tree without a rebuild. It has no volumes and no network, so it
# cannot reach the live database, ComfyUI or the internet. It is removed when
# it exits.
#
# Git Bash on Windows, or any POSIX sh with Docker.
set -eu

IMAGE="${OWUI_TEST_IMAGE:-open-webui-voice-plus:latest}"
cd "$(dirname "$0")/.."
# Docker Desktop wants C:/... host paths; pwd -W gives that under Git Bash.
ROOT="$(pwd -W 2>/dev/null || pwd)"

echo "test_backend: image $IMAGE ($(docker image inspect -f '{{.Id}}' "$IMAGE" 2>/dev/null | cut -c8-19))" >&2

# The secret is a dummy: open_webui.env refuses to import without one.
MSYS_NO_PATHCONV=1 exec docker run --rm \
	--label owui-fork-test=1 \
	--network none \
	-e WEBUI_SECRET_KEY=test-only \
	-e PYTHONPATH=/app/backend \
	-e PYTHONDONTWRITEBYTECODE=1 \
	-v "$ROOT/backend:/src/backend:ro" \
	-v "$ROOT/scripts:/src/scripts:ro" \
	--entrypoint sh \
	"$IMAGE" /src/scripts/test_backend_entry.sh "$@"
