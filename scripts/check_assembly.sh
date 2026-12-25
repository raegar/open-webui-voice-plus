#!/bin/sh
# Assemble the backend on the host the way the image build does, and check it.
# No Docker; a few seconds.
#
#   scripts/check_assembly.sh                         # check
#   scripts/check_assembly.sh --write-expected        # accept what the patches now produce
#   scripts/check_assembly.sh --write-upstream-list   # refresh the list of upstream's files
#
# It takes upstream's backend from git at the Dockerfile's UPSTREAM_REV, runs
# scripts/overlay_backend.py and scripts/patch_upstream.py on it, and then:
#   - compares the patched files with scripts/patch_upstream.expected;
#   - runs the static half of scripts/check_image.py (patched lines present,
#     every import between fork files and upstream resolves);
#   - proves the patch script refuses a missing anchor, a doubled anchor and a
#     second run, and that the check notices a missing fork module;
#   - checks scripts/upstream_backend_files.txt against upstream;
#   - lists upstream files the checkout changes that the image does not take.
#
# Needs the upstream commit in the local repository. A fresh clone does not
# have it; the script then says how to fetch it and exits 0 with SKIPPED.
set -eu
cd "$(dirname "$0")/.."

fail() {
	echo "check_assembly: FAILED: $*" >&2
	exit 1
}

PY=""
for candidate in python3 python py; do
	if "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1; then
		PY="$candidate"
		break
	fi
done
[ -n "$PY" ] || fail "no Python 3.9+ on the PATH"

REV="$(sed -n 's/^ARG UPSTREAM_REV=//p' Dockerfile | tr -d '\r')"
[ -n "$REV" ] || fail "the Dockerfile has no ARG UPSTREAM_REV line"
if ! git cat-file -e "$REV^{commit}" 2>/dev/null; then
	echo "check_assembly: SKIPPED: upstream commit $REV is not in this repository."
	echo "  fetch it with: git fetch https://github.com/open-webui/open-webui $REV"
	exit 0
fi

LIST=scripts/upstream_backend_files.txt
EXPECTED=scripts/patch_upstream.expected
PATCHED="main.py config.py routers/pipelines.py routers/audio.py"

upstream_list() {
	git ls-tree -r --name-only "$REV" -- backend/open_webui/utils backend/open_webui/models backend/open_webui/routers |
		sed 's|^backend/open_webui/||' | LC_ALL=C sort
}

if [ "${1:-}" = "--write-upstream-list" ]; then
	{
		grep '^#' "$LIST" | grep -v '^# rev '
		echo "# rev $REV"
		upstream_list
	} >"$LIST.new"
	mv "$LIST.new" "$LIST"
	echo "check_assembly: wrote $LIST for $REV"
	exit 0
fi

# deploy.sh exports MSYS_NO_PATHCONV=1 for its docker calls. Here it would stop
# Git Bash turning /tmp/... into a Windows path for python, which then cannot
# find the folder. Nothing in this script calls docker.
unset MSYS_NO_PATHCONV
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
APP="$TMP/backend/open_webui"

git archive "$REV" backend/open_webui | tar -x -C "$TMP"
mkdir "$TMP/pristine"
cp "$APP/main.py" "$APP/config.py" "$TMP/pristine/"

"$PY" -B scripts/overlay_backend.py backend/open_webui "$APP" >"$TMP/overlay.log" || fail "overlay_backend.py (see above)"
"$PY" -B scripts/patch_upstream.py "$APP" >/dev/null || fail "patch_upstream.py (see above)"

sums() {
	for file in $PATCHED; do
		(cd "$APP" && sha256sum "$file") | sed 's/ \*/  /'
	done
}

if [ "${1:-}" = "--write-expected" ]; then
	{
		grep '^#' "$EXPECTED"
		echo "rev $REV"
		sums
	} >"$EXPECTED.new"
	mv "$EXPECTED.new" "$EXPECTED"
	echo "check_assembly: wrote $EXPECTED for $REV"
	exit 0
fi

grep -q "^rev $REV\$" "$EXPECTED" || fail "$EXPECTED is for another upstream revision; see its header"
sums >"$TMP/sums"
grep -v -e '^#' -e '^rev ' "$EXPECTED" | diff - "$TMP/sums" >"$TMP/sums.diff" || {
	cat "$TMP/sums.diff" >&2
	fail "the patched files differ from $EXPECTED (expected <, got >). If the change is deliberate: $0 --write-expected"
}
echo "ok    patched main.py, config.py, pipelines.py and audio.py match $EXPECTED"

"$PY" -B scripts/check_image.py --static "$APP" || fail "check_image.py --static on the assembled backend"

# The guards must bite. Each case starts from upstream's own main.py.
expect_refusal() {
	what="$1"
	if "$PY" -B scripts/patch_upstream.py "$TMP/case" >"$TMP/case.log" 2>&1; then
		fail "patch_upstream.py accepted $what"
	fi
}
rm -rf "$TMP/case" && mkdir -p "$TMP/case/routers"
cp "$TMP/pristine/config.py" "$TMP/case/"
grep -v '^    asyncio.create_task(periodic_usage_pool_cleanup())$' "$TMP/pristine/main.py" >"$TMP/case/main.py"
expect_refusal "a main.py without the scheduler's anchor line"
sed 's/^    images,$/    images,\n    images,/' "$TMP/pristine/main.py" >"$TMP/case/main.py"
expect_refusal "a main.py with a doubled anchor line"
cp "$APP/main.py" "$TMP/case/main.py"
expect_refusal "an already patched main.py"
echo "ok    patch_upstream.py refuses a missing anchor, a doubled anchor and a second run"

mv "$APP/utils/scheduler.py" "$TMP/scheduler.py"
if "$PY" -B scripts/check_image.py --static "$APP" >"$TMP/case.log" 2>&1; then
	fail "check_image.py did not notice a missing fork module"
fi
grep -q 'open_webui.utils.scheduler, which is not in the image' "$TMP/case.log" ||
	fail "check_image.py failed for another reason than the missing module: $(cat "$TMP/case.log")"
mv "$TMP/scheduler.py" "$APP/utils/scheduler.py"
echo "ok    check_image.py notices a fork module missing from the image"

upstream_list >"$TMP/upstream"
grep -v '^#' "$LIST" | tr -d '\r' | diff - "$TMP/upstream" >"$TMP/list.diff" || {
	cat "$TMP/list.diff" >&2
	fail "$LIST does not match upstream at $REV: $0 --write-upstream-list"
}
echo "ok    $LIST matches upstream"

# Upstream files the checkout edits. Only those overlay_backend.py replaces
# reach the image; an edit to any other one changes nothing in the app.
BASE="$(git merge-base HEAD "$REV" 2>/dev/null || true)"
if [ -n "$BASE" ]; then
	git diff --name-only --diff-filter=M "$BASE" -- backend/open_webui | sed 's|^backend/open_webui/||' |
		grep -v '^test/' >"$TMP/modified" || true
	"$PY" -B -c "
import sys
sys.path.insert(0, 'scripts')
import overlay_backend
dead = [l.strip() for l in open(sys.argv[1]) if l.strip() and l.strip() not in overlay_backend.REPLACED]
if dead:
    print('note  the checkout changes these upstream files, but the image keeps its own copy of each')
    print('      (main.py, config.py and routers/pipelines.py get their edits from patch_upstream.py):')
    for rel in dead:
        print('        ' + rel)
" "$TMP/modified"
fi

echo "check_assembly: all checks passed"
