# Build custom Open WebUI with noise-adaptive voice
#
# The base is pinned by digest: upstream 0.8.12 (revision 9bd84258d, 2026-03-27).
# Every patch below is written against that layout. The floating :main tag is
# now many releases ahead, and building on it fails at the first assertion.
# To move the base, change the digest and the version check together.
FROM ghcr.io/open-webui/open-webui@sha256:b8095f79a6a8ffad8f830bdacc9b5b0aef805689b31bca0b065cc2424d3cfaeb AS base
FROM node:20-slim AS builder
WORKDIR /build
# Copy local source (avoids git clone cache issues and allows local-only changes)
COPY package.json package-lock.json* ./
RUN npm install --legacy-peer-deps
COPY . .
RUN NODE_OPTIONS=--max-old-space-size=4096 APP_BUILD_HASH="$(date +%s)" npm run build
FROM base
RUN grep -q '"version": "0.8.12"' /app/package.json \
    || { echo "Base image is not Open WebUI 0.8.12; the patches below assume that layout." >&2; exit 1; }
COPY --from=builder /build/build /app/build
# Python backend patches (not part of the npm build)
COPY --from=builder /build/backend/open_webui/utils/middleware.py /app/backend/open_webui/utils/middleware.py
COPY --from=builder /build/backend/open_webui/utils/character_personality.py /app/backend/open_webui/utils/character_personality.py
COPY --from=builder /build/backend/open_webui/utils/chat_instructions.py /app/backend/open_webui/utils/chat_instructions.py
COPY --from=builder /build/backend/open_webui/utils/user_turn_narration.py /app/backend/open_webui/utils/user_turn_narration.py
COPY --from=builder /build/backend/open_webui/utils/task.py /app/backend/open_webui/utils/task.py
COPY --from=builder /build/backend/open_webui/utils/tools.py /app/backend/open_webui/utils/tools.py
# Patch tools.py — add has_tool_server_access stub (referenced by middleware.py but missing from fork)
RUN printf '\n\ndef has_tool_server_access(user, server_connection: dict) -> bool:\n    return True\n' >> /app/backend/open_webui/utils/tools.py
COPY --from=builder /build/backend/open_webui/routers/tasks.py /app/backend/open_webui/routers/tasks.py
COPY --from=builder /build/backend/open_webui/routers/auths.py /app/backend/open_webui/routers/auths.py
COPY --from=builder /build/backend/open_webui/routers/images.py /app/backend/open_webui/routers/images.py
COPY --from=builder /build/backend/open_webui/routers/videos.py /app/backend/open_webui/routers/videos.py
COPY --from=builder /build/backend/open_webui/utils/videos /app/backend/open_webui/utils/videos
COPY --from=builder /build/backend/open_webui/models/video_characters.py /app/backend/open_webui/models/video_characters.py
# Private chats for work mode: the fork's own table and router.
COPY --from=builder /build/backend/open_webui/models/private_chats.py /app/backend/open_webui/models/private_chats.py
COPY --from=builder /build/backend/open_webui/routers/privacy.py /app/backend/open_webui/routers/privacy.py
# Patch main.py — add REPLACE_EMDASH_WITH_SEMICOLON import and app.state assignment
RUN sed -i 's/    RESPONSE_WATERMARK,$/    RESPONSE_WATERMARK,\n    REPLACE_EMDASH_WITH_SEMICOLON,/' /app/backend/open_webui/main.py
RUN sed -i 's/app\.state\.config\.RESPONSE_WATERMARK = RESPONSE_WATERMARK/app.state.config.RESPONSE_WATERMARK = RESPONSE_WATERMARK\napp.state.config.REPLACE_EMDASH_WITH_SEMICOLON = REPLACE_EMDASH_WITH_SEMICOLON/' /app/backend/open_webui/main.py
# Patch config.py — add REPLACE_EMDASH_WITH_SEMICOLON persistent config
RUN sed -i 's/RESPONSE_WATERMARK = PersistentConfig/REPLACE_EMDASH_WITH_SEMICOLON = PersistentConfig(\n    "REPLACE_EMDASH_WITH_SEMICOLON",\n    "ui.replace_emdash_with_semicolon",\n    os.environ.get("REPLACE_EMDASH_WITH_SEMICOLON", "False") == "True",\n)\n\nRESPONSE_WATERMARK = PersistentConfig/' /app/backend/open_webui/config.py
# MiniMax H3 video generation configuration and API registration.
# Each patch has an assertion so an incompatible upstream layout fails the build loudly.
RUN sed -i 's/ENABLE_IMAGE_GENERATION = PersistentConfig/ENABLE_VIDEO_GENERATION = PersistentConfig(\n    "ENABLE_VIDEO_GENERATION",\n    "video_generation.enable",\n    os.environ.get("ENABLE_VIDEO_GENERATION", "false").lower() == "true",\n)\n\nCOMFYUI_VIDEO_BASE_URL = PersistentConfig(\n    "COMFYUI_VIDEO_BASE_URL",\n    "video_generation.comfyui.base_url",\n    os.getenv("COMFYUI_VIDEO_BASE_URL", "http:\/\/host.docker.internal:8188"),\n)\n\nCOMFYUI_VIDEO_API_KEY = PersistentConfig(\n    "COMFYUI_VIDEO_API_KEY",\n    "video_generation.comfyui.api_key",\n    os.getenv("COMFYUI_VIDEO_API_KEY", ""),\n)\n\nCOMFYUI_VIDEO_TIMEOUT = PersistentConfig(\n    "COMFYUI_VIDEO_TIMEOUT",\n    "video_generation.comfyui.timeout",\n    int(os.getenv("COMFYUI_VIDEO_TIMEOUT", "600")),\n)\n\nENABLE_IMAGE_GENERATION = PersistentConfig/' /app/backend/open_webui/config.py \
    && grep -q 'COMFYUI_VIDEO_TIMEOUT' /app/backend/open_webui/config.py
RUN sed -i 's/    images,$/    images,\n    videos,/' /app/backend/open_webui/main.py \
    && sed -i 's/    IMAGE_STEPS,$/    IMAGE_STEPS,\n    ENABLE_VIDEO_GENERATION,\n    COMFYUI_VIDEO_BASE_URL,\n    COMFYUI_VIDEO_API_KEY,\n    COMFYUI_VIDEO_TIMEOUT,/' /app/backend/open_webui/main.py \
    && sed -i 's/app\.state\.config\.COMFYUI_WORKFLOW_NODES = COMFYUI_WORKFLOW_NODES/app.state.config.COMFYUI_WORKFLOW_NODES = COMFYUI_WORKFLOW_NODES\napp.state.config.ENABLE_VIDEO_GENERATION = ENABLE_VIDEO_GENERATION\napp.state.config.COMFYUI_VIDEO_BASE_URL = COMFYUI_VIDEO_BASE_URL\napp.state.config.COMFYUI_VIDEO_API_KEY = COMFYUI_VIDEO_API_KEY\napp.state.config.COMFYUI_VIDEO_TIMEOUT = COMFYUI_VIDEO_TIMEOUT/' /app/backend/open_webui/main.py \
    && sed -i "s|app.include_router(images.router, prefix='/api/v1/images', tags=\['images'\])|app.include_router(images.router, prefix='/api/v1/images', tags=['images'])\napp.include_router(videos.router, prefix='/api/v1/videos', tags=['videos'])|" /app/backend/open_webui/main.py \
    && sed -i "s/'enable_image_generation': app\.state\.config\.ENABLE_IMAGE_GENERATION,/'enable_image_generation': app.state.config.ENABLE_IMAGE_GENERATION,\n                    'enable_video_generation': app.state.config.ENABLE_VIDEO_GENERATION,/" /app/backend/open_webui/main.py \
    && grep -q 'include_router(videos.router' /app/backend/open_webui/main.py \
    && grep -q "'enable_video_generation'" /app/backend/open_webui/main.py
# Register the privacy router next to videos, which the step above just added.
RUN sed -i 's/^    videos,$/    videos,\n    privacy,/' /app/backend/open_webui/main.py \
    && sed -i "s|app.include_router(videos.router, prefix='/api/v1/videos', tags=\['videos'\])|app.include_router(videos.router, prefix='/api/v1/videos', tags=['videos'])\napp.include_router(privacy.router, prefix='/api/v1/privacy', tags=['privacy'])|" /app/backend/open_webui/main.py \
    && grep -q '^    privacy,$' /app/backend/open_webui/main.py \
    && grep -q 'include_router(privacy.router' /app/backend/open_webui/main.py
# Pipeline filters (the persistent memory pipeline) follow the chat's filter toggles;
# upstream runs them on every chat. The script asserts upstream's layout.
COPY --from=builder /build/scripts/patch_pipeline_filter_toggle.py /tmp/patch_pipeline_filter_toggle.py
RUN python3 /tmp/patch_pipeline_filter_toggle.py /app/backend/open_webui/routers/pipelines.py \
    && grep -q '_is_toggleable_pipeline' /app/backend/open_webui/routers/pipelines.py \
    && rm /tmp/patch_pipeline_filter_toggle.py
# Voice transcription: an empty or unreadable recording gets a clear 400 instead of
# upstream's "stat: path should be string ... not NoneType". The script asserts the layout.
COPY --from=builder /build/scripts/patch_empty_recording.py /tmp/patch_empty_recording.py
RUN python3 /tmp/patch_empty_recording.py /app/backend/open_webui/routers/audio.py \
    && grep -q 'The recording was empty' /app/backend/open_webui/routers/audio.py \
    && rm /tmp/patch_empty_recording.py
# Game Master: the fork's own tables, pass logic and router, registered after privacy.
COPY --from=builder /build/backend/open_webui/models/game_master.py /app/backend/open_webui/models/game_master.py
COPY --from=builder /build/backend/open_webui/utils/game_master.py /app/backend/open_webui/utils/game_master.py
COPY --from=builder /build/backend/open_webui/routers/game_master.py /app/backend/open_webui/routers/game_master.py
RUN sed -i 's/^    privacy,$/    privacy,\n    game_master,/' /app/backend/open_webui/main.py \
    && sed -i "s|app.include_router(privacy.router, prefix='/api/v1/privacy', tags=\['privacy'\])|app.include_router(privacy.router, prefix='/api/v1/privacy', tags=['privacy'])\napp.include_router(game_master.router, prefix='/api/v1/gm', tags=['game-master'])|" /app/backend/open_webui/main.py \
    && grep -q '^    game_master,$' /app/backend/open_webui/main.py \
    && grep -q 'include_router(game_master.router' /app/backend/open_webui/main.py
# Memories browser over the persistent memory pipeline's store, registered after game_master.
COPY --from=builder /build/backend/open_webui/utils/memory_store.py /app/backend/open_webui/utils/memory_store.py
COPY --from=builder /build/backend/open_webui/utils/memory_characters.py /app/backend/open_webui/utils/memory_characters.py
COPY --from=builder /build/backend/open_webui/routers/memory_browser.py /app/backend/open_webui/routers/memory_browser.py
RUN sed -i 's/^    game_master,$/    game_master,\n    memory_browser,/' /app/backend/open_webui/main.py \
    && sed -i "s|app.include_router(game_master.router, prefix='/api/v1/gm', tags=\['game-master'\])|app.include_router(game_master.router, prefix='/api/v1/gm', tags=['game-master'])\napp.include_router(memory_browser.router, prefix='/api/v1/memory-browser', tags=['memory-browser'])|" /app/backend/open_webui/main.py \
    && grep -q '^    memory_browser,$' /app/backend/open_webui/main.py \
    && grep -q 'include_router(memory_browser.router' /app/backend/open_webui/main.py
# Messages an agent sends without being asked, registered after memory_browser.
COPY --from=builder /build/backend/open_webui/utils/incoming_messages.py /app/backend/open_webui/utils/incoming_messages.py
COPY --from=builder /build/backend/open_webui/routers/incoming_messages.py /app/backend/open_webui/routers/incoming_messages.py
RUN sed -i 's/^    memory_browser,$/    memory_browser,\n    incoming_messages,/' /app/backend/open_webui/main.py \
    && sed -i "s|app.include_router(memory_browser.router, prefix='/api/v1/memory-browser', tags=\['memory-browser'\])|app.include_router(memory_browser.router, prefix='/api/v1/memory-browser', tags=['memory-browser'])\napp.include_router(incoming_messages.router, prefix='/api/v1/incoming-messages', tags=['incoming-messages'])|" /app/backend/open_webui/main.py \
    && grep -q '^    incoming_messages,$' /app/backend/open_webui/main.py \
    && grep -q 'include_router(incoming_messages.router' /app/backend/open_webui/main.py
# Scheduled jobs feature (local files — not from fork, no GitHub push needed)
COPY backend/open_webui/models/scheduled_jobs.py /app/backend/open_webui/models/scheduled_jobs.py
COPY backend/open_webui/routers/scheduled_jobs.py /app/backend/open_webui/routers/scheduled_jobs.py
COPY backend/open_webui/utils/scheduler.py /app/backend/open_webui/utils/scheduler.py
# Register scheduled_jobs router in main.py
RUN sed -i 's/from open_webui.routers import (/from open_webui.routers import (\n    scheduled_jobs,/' /app/backend/open_webui/main.py
RUN sed -i "s|app.include_router(tasks.router, prefix='/api/v1/tasks', tags=\['tasks'\])|app.include_router(scheduled_jobs.router, prefix='/api/v1/scheduled-jobs', tags=['scheduled-jobs'])\napp.include_router(tasks.router, prefix='/api/v1/tasks', tags=['tasks'])|" /app/backend/open_webui/main.py
# Start scheduler loop in lifespan hook
RUN sed -i 's/asyncio.create_task(periodic_usage_pool_cleanup())/asyncio.create_task(periodic_usage_pool_cleanup())\n    from open_webui.utils.scheduler import scheduler_loop\n    asyncio.create_task(scheduler_loop(app))/' /app/backend/open_webui/main.py
RUN test -f /app/backend/open_webui/utils/character_personality.py && grep -q character_personality /app/backend/open_webui/utils/middleware.py
LABEL description="Open WebUI with adaptive voice threshold"
