#!/bin/sh
# A throwaway copy of the app for checking changes end to end, apart from the
# live container, the real login and any paid provider.
#
#   scripts/dev_instance.sh start     # http://127.0.0.1:3111, no sign-in needed
#   scripts/dev_instance.sh requests  # what the fake provider was sent, one JSON per line
#   scripts/dev_instance.sh logs
#   scripts/dev_instance.sh stop      # removes the container and its data
#
# It has its own empty database (no volume), a fake provider inside the
# container that echoes the last user message (scripts/dev/mock_llm.py), and
# title, tag and follow-up generation switched off so the echo is the only
# model call. Video Studio is enabled but no ComfyUI is reachable from it by
# default; set OWUI_DEV_COMFYUI to a base URL to change that, or set
# OWUI_DEV_FAKE_COMFYUI to a number of seconds to run a stand-in inside the
# container (scripts/dev/mock_comfyui.py) whose "renders" take that long:
#
#   OWUI_DEV_FAKE_COMFYUI=30 scripts/dev_instance.sh start
#   scripts/dev_instance.sh uploads   # what is in the stand-in's input folder
#
# This proves wiring, not how a real model answers a prompt.
set -eu

NAME="${OWUI_DEV_NAME:-open-webui-dev}"
PORT="${OWUI_DEV_PORT:-3111}"
IMAGE="${OWUI_DEV_IMAGE:-open-webui-voice-plus:latest}"
COMFYUI="${OWUI_DEV_COMFYUI:-http://127.0.0.1:9}"
FAKE_COMFYUI="${OWUI_DEV_FAKE_COMFYUI:-}"
if [ -n "$FAKE_COMFYUI" ]; then
	COMFYUI=http://127.0.0.1:8912
fi

cd "$(dirname "$0")/.."
ROOT="$(pwd -W 2>/dev/null || pwd)"
export MSYS_NO_PATHCONV=1

case "${1:-}" in
start)
	docker rm -f "$NAME" >/dev/null 2>&1 || true
	docker run -d --name "$NAME" --label owui-fork-test=1 \
		-p "127.0.0.1:$PORT:8080" \
		-e WEBUI_AUTH=false \
		-e WEBUI_SECRET_KEY=dev-only \
		-e OPENAI_API_BASE_URL=http://127.0.0.1:8911/v1 \
		-e OPENAI_API_KEY=test \
		-e ENABLE_OLLAMA_API=false \
		-e ENABLE_TITLE_GENERATION=false \
		-e ENABLE_TAGS_GENERATION=false \
		-e ENABLE_FOLLOW_UP_GENERATION=false \
		-e ENABLE_VIDEO_GENERATION=true \
		-e COMFYUI_VIDEO_BASE_URL="$COMFYUI" \
		-e COMFYUI_VIDEO_INPUT_DIR=/tmp/comfyui_input \
		-v "$ROOT/scripts/dev/mock_llm.py:/tmp/mock_llm.py:ro" \
		-v "$ROOT/scripts/dev/mock_comfyui.py:/tmp/mock_comfyui.py:ro" \
		"$IMAGE" >/dev/null
	docker exec -d "$NAME" python /tmp/mock_llm.py 8911
	if [ -n "$FAKE_COMFYUI" ]; then
		docker exec -d "$NAME" python /tmp/mock_comfyui.py 8912 /tmp/comfyui_input "$FAKE_COMFYUI"
	fi
	printf 'waiting for %s ' "$NAME"
	i=0
	while [ "$i" -lt 90 ]; do
		if docker exec "$NAME" python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=2)" >/dev/null 2>&1; then
			echo " up: http://127.0.0.1:$PORT"
			exit 0
		fi
		printf '.'
		sleep 2
		i=$((i + 1))
	done
	echo " did not come up; see: $0 logs" >&2
	exit 1
	;;
requests)
	docker exec "$NAME" sh -c 'cat /tmp/mock_llm_requests.jsonl 2>/dev/null || true'
	;;
logs)
	docker logs --tail "${2:-200}" "$NAME"
	;;
uploads)
	docker exec "$NAME" sh -c 'ls -1 /tmp/comfyui_input 2>/dev/null || true'
	;;
stop)
	docker rm -f "$NAME" >/dev/null 2>&1 || true
	echo "removed $NAME"
	;;
*)
	echo "usage: $0 start|requests|uploads|logs|stop" >&2
	exit 2
	;;
esac
