#!/bin/sh
# Runs inside the throwaway container started by scripts/test_backend.sh.
# Overlays the checkout's backend files the same way the Dockerfile does, then
# runs pytest. POSIX sh only.
set -eu

SRC=/src/backend
APP=/app/backend

# Every backend file or directory the Dockerfile COPYs into the image.
grep -E '^COPY (--from=builder /build/)?backend/open_webui/' /src/Dockerfile |
	tr -d '\r' | awk '{print $NF}' |
	while read -r dest; do
		rel="${dest#/app/backend/}"
		if [ ! -e "$SRC/$rel" ]; then
			echo "test_backend: Dockerfile copies $rel but the checkout has no such file" >&2
			exit 1
		fi
		rm -rf "$dest"
		mkdir -p "$(dirname "$dest")"
		cp -r "$SRC/$rel" "$dest"
	done

# The Dockerfile appends this stub when the checkout's tools.py lacks it.
if ! grep -q 'def has_tool_server_access' "$APP/open_webui/utils/tools.py"; then
	printf '\n\ndef has_tool_server_access(user, server_connection: dict) -> bool:\n    return True\n' \
		>>"$APP/open_webui/utils/tools.py"
fi

# Tests run from a scratch copy so pytest never writes into the read-only mount.
rm -rf /tmp/t
mkdir -p /tmp/t
cp -r "$SRC/open_webui/test/utils" /tmp/t/utils
cd /tmp/t/utils

# Arguments naming a test file are taken relative to the tests directory.
exec python -m pytest -q -p no:cacheprovider "$@"
