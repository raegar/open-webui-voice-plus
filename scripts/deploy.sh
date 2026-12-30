#!/bin/sh
# Build, check and deploy the fork, and put the old image back if the new one
# does not come up healthy.
#
#   scripts/deploy.sh               # the whole thing
#   scripts/deploy.sh --dry-run     # say what would be done; change nothing
#   scripts/deploy.sh --wait-healthy <container> [seconds]
#                                   # only wait for a container's health check
#
# What it does, in order:
#   1. Checks the compose file and finds the image the live container runs.
#   2. Tags that image <repo>:rollback-<date>-<time>, before anything is built.
#   3. Builds <repo>:candidate (docker build --pull=false).
#   4. Runs scripts/verify.sh --image <repo>:candidate: unit tests, the image's
#      own checks, and a boot of the candidate in a throwaway container.
#      Nothing below happens unless all of it passes.
#   5. Waits for ComfyUI's queue to be empty. Replacing the container drops any
#      video job in flight, so a deploy waits for a render instead (up to
#      OWUI_QUEUE_WAIT seconds, then gives up without deploying).
#   6. Tags the candidate <repo>:latest and runs `docker compose up -d`.
#   7. Waits for the container's health check. If it is not healthy in time,
#      saves its log, points <repo>:latest back at the rollback tag, runs
#      `docker compose up -d` again and waits for that to be healthy.
#
# Exit status: 0 deployed (or nothing to deploy); 1 not deployed, or deployed
# and rolled back, the old version is running; 2 the rollback failed too and
# the service needs attention.
#
# Settings (environment), with defaults:
#   OWUI_COMPOSE_FILE   docker-compose.yaml
#   OWUI_CONTAINER      open-webui
#   OWUI_IMAGE_REPO     open-webui-voice-plus
#   OWUI_COMFYUI_URL    http://127.0.0.1:8188
#   OWUI_QUEUE_WAIT     1800   seconds to wait for a render to finish
#   OWUI_HEALTH_WAIT    300    seconds to wait for the health check
#   OWUI_KEEP_ROLLBACKS 5      rollback tags kept; older ones are untagged
#   OWUI_SKIP_BUILD     1 = deploy the <repo>:candidate that already exists
#   OWUI_ALLOW_NO_ROLLBACK 1 = go on when no container is running to roll back to
#   OWUI_DOCKER, OWUI_VERIFY   the docker and verify commands (scripts/test_deploy.sh swaps them)
#
# POSIX sh; Git Bash on Windows.
set -eu

COMPOSE_FILE="${OWUI_COMPOSE_FILE:-docker-compose.yaml}"
CONTAINER="${OWUI_CONTAINER:-open-webui}"
REPO="${OWUI_IMAGE_REPO:-open-webui-voice-plus}"
COMFYUI_URL="${OWUI_COMFYUI_URL:-http://127.0.0.1:8188}"
QUEUE_WAIT="${OWUI_QUEUE_WAIT:-1800}"
HEALTH_WAIT="${OWUI_HEALTH_WAIT:-300}"
KEEP_ROLLBACKS="${OWUI_KEEP_ROLLBACKS:-5}"
DOCKER="${OWUI_DOCKER:-docker}"
VERIFY="${OWUI_VERIFY:-sh scripts/verify.sh}"
POLL="${OWUI_POLL_SECONDS:-5}"
export MSYS_NO_PATHCONV=1

say() {
	echo "deploy: $*"
}

die() {
	echo "deploy: $*" >&2
	exit 1
}

# Wait until a container's own health check reports healthy.
# Returns 1 as soon as the container stops or restarts, or when the time is up.
# "unhealthy" alone is not final: the image's health check has no start period,
# so a start that takes over 90 seconds reads unhealthy until the app answers.
wait_healthy() {
	name="$1"
	limit="$2"
	waited=0
	while :; do
		state="$($DOCKER inspect -f '{{.State.Status}} {{.RestartCount}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$name" 2>/dev/null || echo "missing 0 none")"
		set -- $state
		status="$1"
		restarts="$2"
		health="$3"
		if [ "$health" = "healthy" ] && [ "$status" = "running" ] && [ "$restarts" = "0" ]; then
			say "$name is healthy after ${waited}s"
			return 0
		fi
		if [ "$health" = "none" ] && [ "$status" = "running" ]; then
			echo "deploy: $name has no health check to wait for" >&2
			return 1
		fi
		if [ "$restarts" != "0" ] || [ "$status" = "restarting" ] || [ "$status" = "exited" ] || [ "$status" = "dead" ]; then
			echo "deploy: $name is not coming up (status $status, health $health, restarts $restarts)" >&2
			return 1
		fi
		if [ "$waited" -ge "$limit" ]; then
			echo "deploy: $name was not healthy after ${limit}s (status $status, health $health)" >&2
			return 1
		fi
		sleep "$POLL"
		waited=$((waited + POLL))
	done
}

# 0 when ComfyUI is idle or not answering (then nothing can be rendering),
# 1 when something is running or queued.
comfyui_idle() {
	body="$(curl -fsS --max-time 5 "$COMFYUI_URL/api/queue" 2>/dev/null | tr -d ' \t\r\n')" || return 0
	case "$body" in
	*'"queue_running":'*) ;;
	*) return 0 ;; # whatever answered is not a ComfyUI queue
	esac
	case "$body" in
	*'"queue_running":[]'*) ;;
	*) return 1 ;;
	esac
	case "$body" in
	*'"queue_pending":[]'*) return 0 ;;
	*) return 1 ;;
	esac
}

save_log() {
	file="${TMPDIR:-/tmp}/owui-deploy-$1-$STAMP.log"
	$DOCKER logs --tail 200 "$CONTAINER" >"$file" 2>&1 || true
	echo "$file"
}

if [ "${1:-}" = "--wait-healthy" ]; then
	[ -n "${2:-}" ] || die "usage: $0 --wait-healthy <container> [seconds]"
	wait_healthy "$2" "${3:-$HEALTH_WAIT}"
	exit $?
fi

DRY=0
if [ "${1:-}" = "--dry-run" ]; then
	DRY=1
elif [ $# -gt 0 ]; then
	die "usage: $0 [--dry-run | --wait-healthy <container> [seconds]]"
fi

# Commands that change something go through here.
run() {
	if [ "$DRY" = 1 ]; then
		echo "deploy: would run: $*"
	else
		"$@"
	fi
}

cd "$(dirname "$0")/.."
STAMP="$(date +%Y%m%d-%H%M%S)"
CANDIDATE="$REPO:candidate"
ROLLBACK="$REPO:rollback-$STAMP"

# 1. Preflight.
[ -f Dockerfile ] || die "no Dockerfile in $(pwd)"
[ -f "$COMPOSE_FILE" ] || die "no $COMPOSE_FILE in $(pwd)"
grep -q "image: *$REPO:latest" "$COMPOSE_FILE" || die "$COMPOSE_FILE does not run $REPO:latest; this script would deploy nothing"
$DOCKER compose -f "$COMPOSE_FILE" config -q || die "$COMPOSE_FILE is not valid (is WEBUI_SECRET_KEY set in .env?)"

PREV="$($DOCKER inspect -f '{{.Image}}' "$CONTAINER" 2>/dev/null || true)"
if [ -z "$PREV" ]; then
	[ "${OWUI_ALLOW_NO_ROLLBACK:-0}" = 1 ] || die "no container named $CONTAINER, so there is nothing to roll back to. Set OWUI_ALLOW_NO_ROLLBACK=1 to deploy anyway."
	say "no container named $CONTAINER; deploying without a rollback image"
else
	# 2. Keep the running image reachable under a name, before building.
	say "live image ${PREV#sha256:} -> $ROLLBACK"
	run $DOCKER tag "$PREV" "$ROLLBACK"
fi

# 3. Build.
if [ "${OWUI_SKIP_BUILD:-0}" = 1 ]; then
	$DOCKER image inspect "$CANDIDATE" >/dev/null 2>&1 || die "OWUI_SKIP_BUILD=1 but there is no $CANDIDATE"
	say "using the existing $CANDIDATE"
else
	say "building $CANDIDATE"
	run $DOCKER build --pull=false -t "$CANDIDATE" . || die "the build failed; nothing was deployed"
fi

# 4. Gate.
say "checking $CANDIDATE"
run $VERIFY --image "$CANDIDATE" || die "the checks failed; nothing was deployed"

NEW="$($DOCKER image inspect -f '{{.Id}}' "$CANDIDATE" 2>/dev/null || true)"
if [ "$DRY" = 0 ] && [ -n "$PREV" ] && [ "$NEW" = "$PREV" ]; then
	say "$CANDIDATE is the image already running; nothing to deploy"
	$DOCKER rmi "$ROLLBACK" >/dev/null 2>&1 || true
	exit 0
fi

# 5. Do not cut off a render.
waited=0
until comfyui_idle; do
	if [ "$waited" -ge "$QUEUE_WAIT" ]; then
		die "ComfyUI still has work queued after ${QUEUE_WAIT}s; nothing was deployed. $CANDIDATE is built and checked: run again with OWUI_SKIP_BUILD=1."
	fi
	[ "$waited" != 0 ] || say "ComfyUI is rendering; waiting for its queue to empty (up to ${QUEUE_WAIT}s)"
	sleep "$POLL"
	waited=$((waited + POLL))
done
say "ComfyUI's queue is empty"

# 6. Deploy.
run $DOCKER tag "$CANDIDATE" "$REPO:latest"
run $DOCKER compose -f "$COMPOSE_FILE" up -d
if [ "$DRY" = 1 ]; then
	say "would wait up to ${HEALTH_WAIT}s for $CONTAINER to be healthy, and roll back to $ROLLBACK if it is not"
	say "dry run: nothing was changed"
	exit 0
fi

# 7. Health, or back to the old image.
if wait_healthy "$CONTAINER" "$HEALTH_WAIT" && [ "$($DOCKER inspect -f '{{.Image}}' "$CONTAINER")" = "$NEW" ]; then
	say "deployed ${NEW#sha256:}"
	# Old rollback tags pile up; keep the newest few. Only this script's own tags are touched.
	$DOCKER images --format '{{.Tag}}' "$REPO" | grep '^rollback-' | sort -r | tail -n +"$((KEEP_ROLLBACKS + 1))" |
		while read -r tag; do
			$DOCKER rmi "$REPO:$tag" >/dev/null 2>&1 || true
		done
	exit 0
fi

echo "deploy: $CONTAINER is not running the new image healthily. Its log: $(save_log failed)" >&2
if [ -z "$PREV" ]; then
	echo "deploy: there is no earlier image to go back to; the service needs attention" >&2
	exit 2
fi
echo "deploy: rolling back to $ROLLBACK" >&2
if $DOCKER tag "$ROLLBACK" "$REPO:latest" &&
	$DOCKER compose -f "$COMPOSE_FILE" up -d &&
	wait_healthy "$CONTAINER" "$HEALTH_WAIT"; then
	echo "deploy: rolled back; the previous version is running. The new image is still $CANDIDATE." >&2
	exit 1
fi
echo "deploy: the rollback did not come up healthy either: $(save_log rollback)" >&2
echo "deploy: the service needs attention" >&2
exit 2
