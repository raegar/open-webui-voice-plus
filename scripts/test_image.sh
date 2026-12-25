#!/bin/sh
# Check a built image before it is deployed. Nothing is overlaid: this tests the
# image exactly as built.
#
#   scripts/test_image.sh [--boot] [image]     # default image: open-webui-voice-plus:latest
#
# Always: scripts/check_image.py inside a throwaway container (every patched
# line present, every import between fork files and upstream resolves, the app
# imports, each fork router is registered).
# With --boot: also start the app in a second throwaway container, wait for
# /health, and probe one route of each fork router over HTTP
# (scripts/smoke_image.py).
#
# The containers have no volumes and no network, so they cannot reach the live
# database, ComfyUI or any provider, and they publish no port. They are removed
# on exit.
set -eu

BOOT=0
if [ "${1:-}" = "--boot" ]; then
	BOOT=1
	shift
fi
IMAGE="${1:-open-webui-voice-plus:latest}"
cd "$(dirname "$0")/.."
ROOT="$(pwd -W 2>/dev/null || pwd)"
export MSYS_NO_PATHCONV=1

echo "test_image: $IMAGE ($(docker image inspect -f '{{.Id}}' "$IMAGE" | cut -c8-19))"

docker run --rm --network none --label owui-fork-test=1 \
	-e WEBUI_SECRET_KEY=test-only \
	-e PYTHONDONTWRITEBYTECODE=1 \
	-v "$ROOT/scripts:/src/scripts:ro" \
	--entrypoint python3 \
	"$IMAGE" -B /src/scripts/check_image.py /app/backend/open_webui

[ "$BOOT" = 1 ] || exit 0

NAME="owui-image-check-$$"
cleanup() {
	docker rm -f "$NAME" >/dev/null 2>&1 || true
}
trap cleanup EXIT
trap 'exit 1' INT TERM

docker run -d --name "$NAME" --network none --label owui-fork-test=1 \
	-e WEBUI_SECRET_KEY=smoke-only \
	-e ENABLE_OLLAMA_API=false \
	-e ENABLE_OPENAI_API=false \
	-e OFFLINE_MODE=true \
	-v "$ROOT/scripts:/src/scripts:ro" \
	"$IMAGE" >/dev/null

printf 'test_image: starting the app '
i=0
up=0
while [ "$i" -lt 90 ]; do
	if [ "$(docker inspect -f '{{.State.Running}}' "$NAME" 2>/dev/null)" != "true" ]; then
		break
	fi
	if docker exec "$NAME" python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=2)" >/dev/null 2>&1; then
		up=1
		break
	fi
	printf '.'
	sleep 2
	i=$((i + 1))
done
echo
if [ "$up" != 1 ]; then
	echo "test_image: FAILED: the app did not come up. Last log lines:" >&2
	docker logs --tail 60 "$NAME" >&2 || true
	exit 1
fi

docker exec "$NAME" python3 -B /src/scripts/smoke_image.py

if docker logs "$NAME" 2>&1 | grep -q 'Traceback (most recent call last)'; then
	echo "test_image: FAILED: the start-up log has a traceback:" >&2
	docker logs "$NAME" 2>&1 | grep -B2 -A25 'Traceback (most recent call last)' | head -80 >&2
	exit 1
fi
echo "ok    no traceback in the start-up log"
if docker logs "$NAME" 2>&1 | grep -q 'Scheduled job runner started'; then
	echo "ok    the scheduled job runner started"
else
	echo "note  the log has no 'Scheduled job runner started' line (check_image.py already proved the hook starts it)"
fi
echo "test_image: all checks passed"
