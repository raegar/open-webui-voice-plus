# Open WebUI fork: upstream image + this repo's frontend + the fork's backend files and patches
#
# The base is pinned by digest: upstream 0.8.12 (revision 9bd84258d, 2026-03-27).
# Every patch below is written against that layout. The floating :main tag is
# now many releases ahead, and building on it fails at the revision check.
# To move the base, change the digest and UPSTREAM_REV together, then run
# scripts/check_assembly.sh (it says how to refresh the files that follow the base).
# On a machine where the base came from `docker load` and has no digest:
#   docker build --build-arg BASE_IMAGE=<local name of that image> ...
ARG BASE_IMAGE=ghcr.io/open-webui/open-webui@sha256:b8095f79a6a8ffad8f830bdacc9b5b0aef805689b31bca0b065cc2424d3cfaeb
FROM ${BASE_IMAGE} AS base
FROM node:20-slim AS builder
WORKDIR /build
# Copy local source (avoids git clone cache issues and allows local-only changes)
COPY package.json package-lock.json* ./
RUN npm install --legacy-peer-deps
COPY . .
RUN NODE_OPTIONS=--max-old-space-size=4096 APP_BUILD_HASH="$(date +%s)" npm run build
FROM base
ARG UPSTREAM_REV=9bd84258d09eefe7bf975878fb0e31a5dadfe0f8
RUN [ "$WEBUI_BUILD_VERSION" = "$UPSTREAM_REV" ] \
    || { echo "Base image is upstream revision '$WEBUI_BUILD_VERSION', expected $UPSTREAM_REV (0.8.12); the patches below assume that layout." >&2; exit 1; }
COPY --from=builder /build/build /app/build
# The backend is upstream's, plus the fork's files and edits (not part of the npm build):
#   overlay_backend.py  copies the fork's own modules (every file under utils/, models/
#                       and routers/ that upstream does not have; a new module needs no
#                       line here) and the few upstream files the fork replaces whole;
#   patch_upstream.py   edits upstream's main.py, config.py, routers/pipelines.py and
#                       routers/audio.py in place. Every edit asserts its anchor, so an
#                       incompatible upstream layout fails the build loudly.
# A backend file that neither script installs is not live.
RUN --mount=type=bind,source=scripts,target=/fork/scripts \
    --mount=type=bind,source=backend/open_webui,target=/fork/open_webui \
    python3 -B /fork/scripts/overlay_backend.py /fork/open_webui /app/backend/open_webui \
    && python3 -B /fork/scripts/patch_upstream.py /app/backend/open_webui
# Prove the result starts: every patched line is there, every module the fork's code
# imports is in the image, the app imports, and each fork router is registered.
# No network; its scratch database and temp files live on a tmpfs and are not kept.
RUN --network=none --mount=type=bind,source=scripts,target=/fork/scripts --mount=type=tmpfs,target=/tmp \
    mkdir /tmp/owui-check \
    && DATA_DIR=/tmp/owui-check WEBUI_SECRET_KEY=test-only PYTHONDONTWRITEBYTECODE=1 \
    python3 -B /fork/scripts/check_image.py /app/backend/open_webui
LABEL description="Open WebUI personal fork (video studio, characters, game master, memory, voice)"
