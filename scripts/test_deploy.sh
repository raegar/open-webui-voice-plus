#!/bin/sh
# Tests for scripts/deploy.sh that deploy nothing.
#
#   scripts/test_deploy.sh
#
# deploy.sh is run against a pretend `docker` and a pretend ComfyUI queue (both
# small scripts written into a temp folder), so every path can be exercised:
# a good deploy, a candidate that never gets healthy and is rolled back, a
# rollback that fails too, a failed build, failed checks, a render in progress,
# nothing to deploy, and --dry-run. No real container, image or compose project
# is touched.
set -eu
cd "$(dirname "$0")/.."

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
S="$TMP/state"
mkdir -p "$TMP/bin"

# The pretend docker. Images are files under $S/tags holding an image id; the
# container is the file $S/container; ids listed in $S/bad never get healthy.
cat >"$TMP/docker" <<'STUB'
#!/bin/sh
S="$OWUI_STUB_STATE"
echo "$*" >>"$S/calls"
key() { echo "$1" | tr ':/' '__'; }
resolve() {
	case "$1" in
	sha256:*) echo "$1" ;;
	*) cat "$S/tags/$(key "$1")" 2>/dev/null ;;
	esac
}
case "$1" in
inspect)
	[ -f "$S/container" ] || exit 1
	case "$3" in
	'{{.Image}}') cat "$S/container" ;;
	*)
		if grep -qx "$(cat "$S/container")" "$S/bad" 2>/dev/null; then
			echo "running 0 unhealthy"
		else
			echo "running 0 healthy"
		fi
		;;
	esac
	;;
image)
	id="$(resolve "$(eval echo \"\$$#\")")"
	[ -n "$id" ] || exit 1
	echo "$id"
	;;
tag)
	id="$(resolve "$2")"
	[ -n "$id" ] || exit 1
	echo "$id" >"$S/tags/$(key "$3")"
	;;
build)
	[ ! -f "$S/build_fails" ] || exit 1
	cat "$S/build_id" >"$S/tags/$(key "$4")"
	;;
compose)
	case "$4" in
	up) cat "$S/tags/open-webui-voice-plus_latest" >"$S/container" ;;
	esac
	;;
images)
	ls "$S/tags" | sed -n 's/^open-webui-voice-plus_//p'
	;;
rmi)
	rm -f "$S/tags/$(key "$2")"
	;;
logs)
	echo "pretend log"
	;;
*)
	exit 1
	;;
esac
STUB

# The pretend ComfyUI: `curl` prints whatever $S/queue holds.
cat >"$TMP/bin/curl" <<'STUB'
#!/bin/sh
cat "$OWUI_STUB_STATE/queue" 2>/dev/null
STUB
chmod +x "$TMP/bin/curl"

OLD=sha256:1111
NEW=sha256:2222

fresh() {
	rm -rf "$S"
	mkdir -p "$S/tags"
	: >"$S/calls"
	echo "$OLD" >"$S/container"
	echo "$OLD" >"$S/tags/open-webui-voice-plus_latest"
	echo "$NEW" >"$S/build_id"
	echo '{"queue_running": [], "queue_pending": []}' >"$S/queue"
}

deploy() {
	status=0
	PATH="$TMP/bin:$PATH" OWUI_STUB_STATE="$S" OWUI_DOCKER="sh $TMP/docker" \
		OWUI_VERIFY="${VERIFY_CMD:-true}" OWUI_POLL_SECONDS=1 OWUI_QUEUE_WAIT=2 OWUI_HEALTH_WAIT=2 \
		TMPDIR="$TMP" sh scripts/deploy.sh "$@" >"$TMP/out" 2>&1 || status=$?
}

failures=0
check() {
	if eval "$2"; then
		echo "ok    $CASE: $1"
	else
		echo "FAIL  $CASE: $1"
		sed 's/^/        /' "$TMP/out"
		failures=$((failures + 1))
	fi
}
running() { cat "$S/container"; }
latest() { cat "$S/tags/open-webui-voice-plus_latest"; }
called() { grep -q "$1" "$S/calls"; }

CASE="good deploy"
fresh
deploy
check "exit 0" '[ "$status" = 0 ]'
check "the new image is running" '[ "$(running)" = "$NEW" ]'
check "the old image has a rollback tag" 'grep -qx "$OLD" "$S"/tags/open-webui-voice-plus_rollback-*'
check "the rollback tag was made before the build" '[ "$(grep -n "^tag $OLD" "$S/calls" | cut -d: -f1)" -lt "$(grep -n "^build" "$S/calls" | cut -d: -f1)" ]'
check "it used docker compose up -d" 'called "^compose -f docker-compose.yaml up -d"'

CASE="candidate never healthy"
fresh
echo "$NEW" >"$S/bad"
deploy
check "exit 1" '[ "$status" = 1 ]'
check "the old image is running again" '[ "$(running)" = "$OLD" ]'
check ":latest points at the old image again" '[ "$(latest)" = "$OLD" ]'
check "the failed container's log was saved" 'ls "$TMP"/owui-deploy-failed-*.log >/dev/null 2>&1'

CASE="rollback fails too"
fresh
printf '%s\n%s\n' "$NEW" "$OLD" >"$S/bad"
deploy
check "exit 2" '[ "$status" = 2 ]'

CASE="checks fail"
fresh
VERIFY_CMD=false deploy
check "exit 1" '[ "$status" = 1 ]'
check "the container was not touched" '[ "$(running)" = "$OLD" ] && ! called "^compose -f docker-compose.yaml up"'
check ":latest was not moved" '[ "$(latest)" = "$OLD" ]'

CASE="build fails"
fresh
: >"$S/build_fails"
deploy
check "exit 1" '[ "$status" = 1 ]'
check "the container was not touched" '! called "^compose -f docker-compose.yaml up"'

CASE="render in progress"
fresh
echo '{"queue_running": [[1, "abc"]], "queue_pending": []}' >"$S/queue"
deploy
check "exit 1" '[ "$status" = 1 ]'
check "the container was not touched" '[ "$(running)" = "$OLD" ] && ! called "^compose -f docker-compose.yaml up"'
echo '{"queue_running": [], "queue_pending": [[2, "def"]]}' >"$S/queue"
deploy
check "a queued job also blocks it" '[ "$status" = 1 ] && ! called "^compose -f docker-compose.yaml up"'

CASE="ComfyUI not running"
fresh
: >"$S/queue"
deploy
check "deploys" '[ "$status" = 0 ] && [ "$(running)" = "$NEW" ]'

CASE="nothing to deploy"
fresh
echo "$OLD" >"$S/build_id"
deploy
check "exit 0 without replacing the container" '[ "$status" = 0 ] && ! called "^compose -f docker-compose.yaml up"'
check "no rollback tag is left behind" '! ls "$S"/tags/open-webui-voice-plus_rollback-* >/dev/null 2>&1'

CASE="dry run"
fresh
deploy --dry-run
check "exit 0" '[ "$status" = 0 ]'
check "nothing was tagged, built or started" '! called "^tag " && ! called "^build" && ! called " up -d"'

CASE="no container to roll back to"
fresh
rm "$S/container"
deploy
check "refuses" '[ "$status" = 1 ] && ! called "^build"'

CASE="old rollback tags"
fresh
for n in 1 2 3 4 5 6 7; do echo "sha256:old$n" >"$S/tags/open-webui-voice-plus_rollback-2026010$n-000000"; done
echo "sha256:keep" >"$S/tags/open-webui-voice-plus_pre-something"
deploy
check "the five newest are kept" '[ "$(ls "$S/tags" | grep -c rollback-)" = 5 ] && [ ! -f "$S/tags/open-webui-voice-plus_rollback-20260101-000000" ]'
check "other tags are left alone" '[ -f "$S/tags/open-webui-voice-plus_pre-something" ]'

echo
if [ "$failures" != 0 ]; then
	echo "test_deploy: $failures check(s) failed" >&2
	exit 1
fi
echo "test_deploy: all checks passed"
