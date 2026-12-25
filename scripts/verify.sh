#!/bin/sh
# Every check the fork has, with one exit status.
#
#   scripts/verify.sh                   # the checkout: quick, no build
#   scripts/verify.sh --image <tag>     # also a built image, before it is deployed
#
# Without --image:
#   1. scripts/check_assembly.sh   the backend assembles from upstream and the patches apply
#   2. npx vitest run              frontend unit tests
#   3. scripts/test_backend.sh     backend tests, in a throwaway container from
#                                  open-webui-voice-plus:latest (or OWUI_TEST_IMAGE)
#                                  with the checkout's fork files installed over it
# With --image <tag>, step 3 runs in <tag>, and then:
#   4. scripts/test_image.sh --boot <tag>   the image as built: the app imports, the fork's
#                                           routers are registered, it starts and answers
#
# Every step runs even if an earlier one fails, so one run shows everything
# that is wrong. Test containers have no volumes and no network.
set -u
cd "$(dirname "$0")/.."

IMAGE=""
if [ "${1:-}" = "--image" ]; then
	IMAGE="${2:-}"
	if [ -z "$IMAGE" ]; then
		echo "usage: $0 [--image <tag>]" >&2
		exit 2
	fi
	export OWUI_TEST_IMAGE="$IMAGE"
elif [ $# -gt 0 ]; then
	echo "usage: $0 [--image <tag>]" >&2
	exit 2
fi

failed=""
step() {
	name="$1"
	shift
	echo
	echo "=== $name"
	if "$@"; then
		echo "=== $name: passed"
	else
		echo "=== $name: FAILED"
		failed="$failed, $name"
	fi
}

step "assembly" sh scripts/check_assembly.sh
step "frontend tests" npx vitest run
step "backend tests" sh scripts/test_backend.sh
if [ -n "$IMAGE" ]; then
	step "image $IMAGE" sh scripts/test_image.sh --boot "$IMAGE"
fi

echo
if [ -n "$failed" ]; then
	echo "verify: FAILED: ${failed#, }" >&2
	exit 1
fi
echo "verify: all checks passed"
