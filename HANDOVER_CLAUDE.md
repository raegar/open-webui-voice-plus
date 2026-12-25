# Claude handover: OWUI MiniMax H3 video generation

## Mission

This repository is the deployable custom Open WebUI fork. The current feature set adds a dedicated **Video Studio** mode backed by a locally running ComfyUI/MiniMax-H3 workflow, while keeping normal chat video generation text-only. Continue development in this repository and preserve the existing Docker-based deployment shape.

## Current state

- Repository: `C:\\AI\\open-webui-voice-plus`
- Branch: `main`, pushed to `origin` (a public GitHub repository: scan for secrets and real character data before every push).
- Live UI: `http://127.0.0.1:3000`
- Live container: `open-webui`, image `open-webui-voice-plus:latest`, port `3000:8080`, restart policy `always`, health status healthy.
- Container mounts: named volume `open-webui` → `/app/backend/data` (user data), bind `E:/Development/productivity/sweet-mail-biscuits` → `/app/sweetmail`, and bind `C:/AI/persistent-ai-memory/.ai_memory` → `/app/ai_memory` (the memory pipeline's database, read by the Memories page).
- Storage: the `D:` drive was failing with write errors and the development tree was migrated to `E:`. Stale copies still exist on `D:`, so never point a mount, script, or config at a `D:` path. The repository itself remains on `C:`; there is no `E:\\AI`.
- ComfyUI/MiniMax-H3: host `http://127.0.0.1:8188`; from Docker use `http://host.docker.internal:8188`.
- Do not put secrets in this document. The live container has a `WEBUI_SECRET_KEY` and other existing environment values; preserve them by inspecting the current container during deployment.

Relevant commits (newest first):

```text
a89622da1 feat: add video generation history
5a89de39e fix: preserve video seeds across regeneration
b0c9662ef feat: add MiniMax video studio
1e677f86b feat: make chat video text-only and add 10s clips
ecbd347bd feat: add MiniMax H3 video generation
```

The working tree should be checked before editing. Preserve unrelated user changes; do not reset or discard them.

## User-visible behavior

### Regular chat

The existing chat video control is intentionally **Text-to-Video only**. It supports 3, 5, and 10 second clips. Images in a normal chat are not passed to the selected chat model for video generation.

### Video Studio

The sidebar has a separate Video Studio mode at `src/routes/(app)/video/+page.svelte`. It deliberately omits ordinary chat bells and whistles, but reuses the model selector and existing OpenAI-compatible chat completion helper for prompt drafting.

Flow:

1. Choose a chat model and workflow mode: Text, Image (first frame), or First + last frame.
2. Upload PNG/JPEG/WebP images (maximum 25 MB each). Images are kept in the browser as data URLs and sent only to the video endpoint; the prompt model receives metadata only (name, MIME type, dimensions, size, and role).
3. Ask the selected chat model to draft an H3 prompt, edit/review the draft, and explicitly approve it.
4. Choose aspect ratio (16:9, 9:16, 1:1), quality (0.2 or 0.4 MP), duration (3, 5, or 10 seconds), and seed.
5. Submit to ComfyUI. Progress/status and errors remain visible during the normal 1–2 minute generation.
6. The resulting MP4 lands in its own **Current video** section, playable inline and downloadable.
7. A separate **Video history** section below it lists previously generated videos loaded from the backend.

The current video and the history are distinct pieces of state (`currentVideo` and `videoHistory`). When a new generation starts, `archiveCurrentVideo()` moves the on-screen video into the history list, so the Current video section always shows exactly one result — the newest. Refreshing the history filters out the current video by URL, because the backend has already persisted it and it would otherwise appear twice.

### Sending a chat scene to the studio

Completed assistant messages carry a **Generate video of this scene** action (`ResponseMessage.svelte`), gated on the same feature flag and permission as the studio itself. It writes a payload to `sessionStorage` under `owui-video-scene-handoff` and navigates to `/video`.

The payload carries the scene (that message's text) plus the previous `SCENE_CONTEXT_TURNS` messages walked back through `createMessagesList`. The surrounding turns matter: character appearance is usually established many messages before the scene being depicted, and the video model has no access to the conversation at all. Both the scene and the context are stripped of `<think>` blocks and detail tags first.

The studio reads the payload once in `onMount` via `consumeSceneHandoff()` and removes it immediately, so reloading `/video` does not silently redraft an old scene. It fills `creativeDirection` with the scene, stores the excerpt in `sceneContext`, prefers the chat's own model if it is still available, forces `text` mode, and then auto-drafts.

When `sceneContext` is set, `draftPrompt()` appends a block instructing the model to describe every character from scratch, to never identify anyone by name alone, to commit to an attribute rather than hedging when the conversation does not state one, and to treat earlier turns as background rather than events to re-stage. A violet banner offers **Back to chat** and **Drop context**.

### Voice references

`MiniMaxH3ReferenceToVideo` exposes four optional autogrow inputs, not just images: `ref_images` (max 9), `ref_audios` (max 3), `ref_videos` (max 3), and `ref_video_audios` (max 3). A character can carry one voice reference, stored as `video_character.voice_file_id`.

The autogrow key prefix comes from the node's own `TemplatePrefix` — `ref_audio_` — so voices wire as `ref_audios.ref_audio_{index}` through `LoadAudio` nodes, mirroring `ref_images.ref_image_{index}`. **ComfyUI silently ignores an unknown autogrow key rather than erroring**, so a typo here produces a silently voice-less video; `test_videos_comfyui.py` asserts the exact shape.

ComfyUI's `/upload/image` does not validate file type — it writes whatever it is given into the input directory, which is where `LoadAudio` reads from — so audio uploads reuse the existing image upload client. `LoadAudio` resolves format by file extension, so `_load_audio_data_url` names the temp file to match the declared content type.

The audio budget is much tighter than the image budget: three voiced characters fill a scene. The chat picker refuses an attach that would exceed it. A voice is only sent when its character also contributes pictures, since an `<Audio N>` label for an unseen character would confuse attribution, and the drafting request states which audio belongs to whom for the same reason picture indices are spelled out.

### Generation timeout

`COMFYUI_VIDEO_TIMEOUT` bounds how long the backend polls ComfyUI for a finished render. The 600s default is **too short for this workflow**: a 15s Ref2VA clip has been observed taking 11m33s. On timeout the wait stops (a prompt still waiting in ComfyUI's own queue is removed from it; one that is rendering is left to finish), so nothing downloads the MP4 and nothing stores it as an Open WebUI file — the render sits finished in ComfyUI's `output/video/` and is invisible to the studio, because the history lists OWUI's own files, not ComfyUI's output directory.

The live container therefore pins `COMFYUI_VIDEO_TIMEOUT=2400`. The deploy script sets it explicitly rather than relying on the inherited environment. It is not persisted in the config DB (`video_generation` is `{}`), so the environment value wins; if someone ever sets it through the admin UI, the stored value takes precedence and the env var stops having an effect.

**Known gap:** a timed-out job is abandoned rather than recoverable. Since 2026-12-25 the job records its ComfyUI `prompt_id`, logs it ("Video job X is ComfyUI prompt Y") and names it in the timeout error, so the finished file can be found by hand. Nothing re-attaches to a prompt after the wait ends or after a restart, and ComfyUI's own `/history` is in-memory and lost when it restarts.

### LoRA toggles and how to roll back

Two independent checkboxes in the studio's generation settings. **Turbo is on by
default**; motion is off. Each adds a model-only LoRA between the UNet and the
nodes consuming it, followed by a sigma shift:

```text
UNet -> [hmmotion 1.0] -> [turbo 0.5] -> MiniMaxH3SigmaShift(video 6, audio 3)
     -> BasicGuider + BasicScheduler
```

Either LoRA on gives `euler` at 12 steps. **Those sampler settings are identical
for every combination on purpose**: toggling one LoRA then changes only which
weights load, so an A/B isolates the LoRA rather than confounding it with a step
count change. The figures come from the hmmotion recommendation; turbo is an
8-step distillation being run at 12, which is safe but more steps than its design
point. A test asserts the settings match across all three on-combinations.

Absent LoRAs are skipped rather than bypassed, so turbo-only chains straight from
the UNet with no hmmotion node present. LoRA files live in
`C:\AI\ComfyUI-H3\models\loras\`. Node ids differ between the text and reference
graphs (`105:6/105:16/105:9/105:17` versus `127/126/124/123`), which is why
`apply_motion_loras` takes them as arguments.

**Rolling back is unticking both boxes**, which restores a graph byte-identical to
the original 20-step `res_multistep` path; a test asserts no LoRA or shift node
appears. Deeper fallbacks: image `open-webui-voice-plus:pre-lora`, commit tag
`known-good-minimax-20s` (`0c3b95302`). Measured: ~4 min per 10s clip at 20 steps,
~3 min with both LoRAs, audio and video both intact.

### Not yet exposed: ref_image_size

The reference node takes `ref_image_size`, currently hardcoded to `"match"`. Its tooltip: `'max'` uses the reference pipeline's 2048px short edge for best identity fidelity, and because reference tokens ride through every sampling step, `'max'` can be several times slower. Worth exposing as a quality toggle if character likeness ever drifts. `ref_videos` and `ref_video_audios` are also unused and would allow motion/soundtrack references.

### Continuing a clip

Every video card (current and history) has **Continue from end**, which chains clips into a longer sequence. `captureFinalFrame()` fetches the MP4 with the bearer token, wraps it in a blob URL, seeks a decoded `<video>` element to `duration - 0.05`, and paints that frame to a canvas as a PNG data URL. Seeking to exactly `duration` lands past the last frame and paints nothing, so the epsilon is required. The blob URL keeps the canvas untainted and avoids re-negotiating auth on the media element.

The captured frame becomes the first-frame anchor: `continueFromVideo()` switches to `first` mode, copies the source clip's aspect ratio and megapixels so the frame matches the workflow resolution, and clears the seed so the new shot gets a fresh random one. There is **no new backend mode** — a continuation is an ordinary `first` / `image` generation whose starting image happens to be captured rather than uploaded.

`continuationSource` holds the source clip while the continuation is being set up. It drives a banner in the Create section, relabels the frame slot, and appends the previous clip's brief to the drafting request so the model writes the next shot instead of restating the last one. It is cleared by `selectMode()` and by uploading a first frame by hand, since either means the anchor is no longer a continuation.

Layout note: the Current video and Video history sections sit **below** the two-column grid, not inside `<main>`. They were originally in the main column, which put the Generate button after the entire history in document order and made it unreachable without scrolling past every past clip. Keep the settings panel ahead of both results sections in document order.

Reference-to-Video is enabled in Video Studio for 1-9 ordered images. Image order maps directly to <Picture 1> through <Picture 9>; image pixels go only to ComfyUI and the prompt model receives metadata and labels.

## Code map

- `src/routes/(app)/video/+page.svelte` — Video Studio UI, prompt drafting/review, upload handling, generation, current-session gallery, persistent history.
- `src/lib/components/layout/Sidebar.svelte` — sidebar navigation entry.
- `src/lib/apis/videos/index.ts` — typed frontend calls for generation and history.
- `backend/open_webui/routers/videos.py` — authenticated generation and history routes, request validation, file storage and metadata.
- `backend/open_webui/utils/videos/comfyui.py` — MiniMax-H3 workflow construction, image upload, queueing, polling and MP4 download.
- `backend/open_webui/test/utils/test_videos_comfyui.py` — focused ComfyUI workflow tests.
- `Dockerfile` — builds from the upstream Open WebUI image and applies the local patches. Treat its patching/assertion logic as authoritative; do not edit the generated image directly.

## API contract

Generation:

```text
POST /api/v1/videos/generations
```

Form fields include `prompt`, `mode` (`text` or `reference`), `aspect_ratio`, `megapixels` (`0.2` or `0.4`), `duration` (`3`, `5`, `10`, or `15`), `seed`, optional `first_frame_data_url`, optional `last_frame_data_url`, ordered `reference_image_data_urls` (or ordered `reference_images`, each `{file_id}` for a picture already on the server or `{data_url}` for a fresh one, which the studio uses so library pictures are not re-uploaded), voice references as `reference_audio_data_urls` or `reference_audio_file_ids`, and optional chat/message IDs. First-frame and first/last-frame workflows use `mode=text` and are inferred from the supplied frame fields.

Image data URLs are validated as PNG/JPEG/WebP and capped at 25 MB. A last frame requires a first frame. Raw data URLs are never written to generation metadata. Stored metadata includes prompt, mode, dimensions/settings, seed, frame-presence flags, and ownership.

Browser-facing generation uses resumable background jobs:

```text
POST /api/v1/videos/generations/jobs
GET  /api/v1/videos/generations/jobs/{job_id}
```

The browser creates and persists a UUID before submission. Submitting the same UUID again is idempotent for its owner, status is strictly user-scoped, and Video Studio resumes polling after sleep, reload, or a temporary network failure. Completed and failed in-memory job records are pruned after 24 hours; the generated MP4 remains in normal OWUI file storage/history. The deployment currently runs one Uvicorn worker, which is required by this in-memory registry. Move jobs to shared database/Redis storage before adding multiple workers or replicas.

History:

```text
GET /api/v1/videos/history?limit=50
DELETE /api/v1/files/{file_id}
```

`limit` is 1–100. Results come from `Files.get_files_by_user_id(user.id)`, so history is strictly user-scoped even for admins. The backend filters video files whose nested `meta.data` contains a generation prompt, returns newest first, and includes file ID/URL/name/type plus prompt, mode, aspect, megapixels, duration, seed, frame flags, and `created_at`.

Video Studio exposes permanent deletion on each history card behind a confirmation dialog. It deliberately uses OWUI's existing authenticated file endpoint, which enforces owner/admin/write access and removes both the file record and stored MP4.

The seed is returned as a string. JavaScript-safe random seeds are generated in `[0, 2**53 - 1]`; this avoids regeneration failures caused by unsafe or malformed values. Omitting `seed` entirely makes the backend pick a fresh random one.

Svelte’s `bind:value` on `<input type="number">` sets the bound variable to `null`, not `''`, when the field is cleared. The Video Studio seed check must treat `null`/`undefined` and `''` alike as “no seed”; a bare `String(seed).trim()` turns `null` into the literal `"null"` and produces a spurious “Seed must be a non-negative whole number” error instead of a new random seed. The seed box is auto-repopulated with the seed that was used after each generation, so clearing it is the deliberate way to get a new one.

## Incoming messages

`POST /api/v1/incoming-messages/` lets an agent the user runs speak first. It takes `content`, `model`, and optionally `model_name`, `title` and `chat_id`, signed in with the user's own API key. It appends an assistant message to that chat, or starts a new chat if the given one is missing, deleted or archived. It returns 409 while a reply is being written there, because saving then would race with it.

- `utils/incoming_messages.py` links the message in both directions (`parentId` and `childrenIds`). `Chats.upsert_message_to_chat_by_id_and_message_id` does not, so do not use it to add messages.
- Open pages get a `chat:message:incoming` event. `+layout.svelte` shows the toast and refreshes the sidebar. `Chat.svelte` reloads the saved chat.
- The same reload runs when a page becomes visible or its socket reconnects. Saving a chat writes the page's whole copy, so a page that slept through a message would otherwise erase it. `utils/chatSync.ts` only takes the saved copy when it contains everything the page has.

## ComfyUI assumptions

The installed tested models are:

```text
minimax_h3_fl2va_pruned_int8_convrot.safetensors
minimax_h3_ref2va_pruned_int8_convrot.safetensors
qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors
minimax_h3_video_vae_fp16.safetensors
minimax_h3_audio_vae_fp32.safetensors
```

The workflow uses the tested FL2VA graph, including node `105:104` (`MiniMaxH3ImageToVideo`) and optional `LoadImage` nodes `114` (first frame) and `115` (last frame). Uploaded pictures and voices are named by content, `owui-video-<32 hex of the SHA-256><ext>`, via ComfyUI `/upload/image` with `overwrite=false`: ComfyUI keeps the existing file when the bytes match, so a reference used in many clips is stored once. Files uploaded before 2026-12-25 are named `owui-video-<32 hex>-<filename>` and are still in ComfyUI's input folder; nothing deletes them.

Reference mode uses the official `MiniMaxH3ReferenceToVideo` graph and dedicated Ref2VA diffusion model. Ordered `LoadImage` nodes are wired into `ref_images.ref_image_0` through `ref_images.ref_image_8`; `ref_image_size` is `match`.

The resolution map is approximately:

```text
16:9: 0.2 MP = 608x352, 0.4 MP = 864x480
9:16: 0.2 MP = 352x608, 0.4 MP = 480x864
1:1:  0.2 MP = 448x448, 0.4 MP = 640x640
```

Frame count is derived from duration at 24 fps and rounded to the workflow’s required 17-frame cadence. Do not change model/node names without checking the installed ComfyUI workflow and the focused tests.

Production T2V/I2V prompts use contiguous `[Xs-Ys]` segments covering the exact duration, with 2-3 segments around 5 seconds and 4-5 around 10 seconds. Ref2VA prompts use the six-section template `subject_definitions`, `summary`, `retention_analysis`, `detailed_description`, `overall_soundscape`, and `non_diegetic_music`. Keep Picture labels stable and in upload order.

### Autostart and crash watchdog

ComfyUI is a native Windows install at `C:\AI\ComfyUI-H3`, not a container. Two scheduled tasks keep it up, and the split between them is deliberate:

| Task | Principal | Triggers | Action |
| --- | --- | --- | --- |
| `ComfyUI-H3-Autostart` | S4U (`jamie`) | logon (30 s delay) + every 5 min | `powershell.exe ... -File C:\AI\ComfyUI-H3\watchdog_guard.ps1` |
| `ComfyUI-H3-Launch` | Interactive (`jamie`) | none — run on demand | `cmd.exe /c start "MiniMax H3 - ComfyUI" /min cmd.exe /c C:\AI\ComfyUI-H3\start_h3_autostart.bat` |

`watchdog_guard.ps1` checks whether ComfyUI is up and, only if it is not, calls `schtasks /run /tn ComfyUI-H3-Launch`. The guard never shows a window; the launcher is the only part allowed to.

**Why the guard runs S4U.** A task with an interactive logon type runs in the user's desktop session, so whatever it starts puts a console on screen — a visible flash every 5 minutes, which is intolerable while screen recording. An S4U ("run whether user is logged on or not") principal runs it off-session with no window at all. Setting an S4U principal **requires elevation**; `Set-ScheduledTask` from a normal session fails with `Access is denied`. There is a `watchdog_guard.vbs` beside the script that achieves the same hiding through `wscript.exe` (a GUI-subsystem host, so no console is created) without needing elevation. It is unreferenced while S4U is in place and kept only as a fallback, since VBScript is deprecated in Windows 11.

**Why the launcher is a separate task.** ComfyUI's own console should be visible when it genuinely starts, and only then. Keeping the launch in its own on-demand task also means the guard can stay silent and window-free without hiding ComfyUI itself.

**The launcher action must invoke the batch file through `cmd.exe /c`.** `START` runs a *batch file* with `cmd /k`, which deliberately leaves the console open after the script exits — documented in `start /?`. Pointing the action straight at the `.bat` strands a dead window on every launch. Naming `cmd.exe` as the target makes `START` treat it as a program and use `/c`. The tradeoff is that a failed launch no longer leaves its error on screen; read `user\comfyui.log` and the Windows Application event log instead.

**Two guards against duplicate copies.** `watchdog_guard.ps1` checks the listening port *and* for a running `python.exe main.py`, because the port binds before model loading finishes and a tick in that gap would otherwise fire a second copy that loads models, fails to bind, and exits. `start_h3_autostart.bat` repeats the port check itself, so a manual run is safe too. Task Scheduler's `MultipleInstances` cannot help here: the launcher's action returns as soon as `start` has spawned the process.

Task Scheduler's own `RestartCount` cannot do the watchdog's job either, for the same reason — every run is recorded as success, so a crash never looks like a failure.

Keep the 5-minute repetition on one trigger only. Putting it on both the logon and time triggers fires the task twice per interval.

ComfyUI crashes are a known, separate problem: `python.exe` / `python312.dll`, exception `0xC0000005`, typically during VAE decode, on a 32 GB machine using the launcher's conservative sub-48 GB flag path. The watchdog restores the service within 5 minutes, but any generation in flight is lost.

**Hangs, not just crashes.** On 2026-10-08 ComfyUI hung for 14 hours while loading the Z-Image text encoder for a Game Master portrait. The last log line was a comfy-aimdo `WDDM VRAM query failed` warning, and the process was stuck in a GPU driver call: it held port 8188, answered no HTTP, and took about a minute to unwind even after being force-ended. The old guard only checked that the port was bound, so it saw this as healthy. Since 2026-10-09 the guard also asks `/system_stats` (20 s timeout) on every tick. After three unanswered ticks in a row (about 10 minutes) it ends the process that owns the port and its venv launcher stub, waits up to two minutes for the port to free, and runs `ComfyUI-H3-Launch`. A process younger than 10 minutes is left alone while it starts. Failed checks and restarts go to `C:\AI\ComfyUI-H3\user\watchdog.log`, with the running count in `watchdog_state.json` beside it.

Two details in the guard matter. First, `taskkill` and `schtasks` are called without `2>&1`: under `$ErrorActionPreference = 'Stop'`, Windows PowerShell 5.1 turns a native command's stderr into a terminating error, and `taskkill` does complain about a process stuck in a driver call, which would abort the guard before it relaunched. Second, it only ends the process holding the port, never every `python.exe`.

**Idle VRAM is freed, because stopping ComfyUI by hand does not stick.** ComfyUI keeps its models in VRAM after a job finishes and has no timeout of its own. On 2026-11-19 an idle ComfyUI was found holding about 13 GB of the 16 GB card, which starved games: RTX Remix got about 2.7 GB and paged every frame. Closing ComfyUI is not a fix, since the guard relaunches it within 5 minutes. So on each tick where ComfyUI answers, the guard also checks whether it is idle. ComfyUI counts as busy when `/queue` has anything running or pending, or when the newest `/history?max_items=1` entry differs from the last one seen. The history check catches short jobs, like portraits, that start and finish between two ticks. After `-IdleMinutesBeforeUnload` (default 10, so 10 to 15 minutes in practice; 0 turns it off) with no activity, it reads the port owner's dedicated VRAM from the `\GPU Process Memory(*)\Dedicated Usage` counters. If that is at least `-UnloadThresholdMB` (default 1024; an empty ComfyUI holds about 200 MB), or the counters cannot be read, it POSTs `/free` with `unload_models` and `free_memory`, once per idle spell. ComfyUI's worker acts on those flags immediately when idle. The cost is a model reload on the first job after a quiet spell. Unloads are logged to `watchdog.log`, and the idle clock (`lastBusy`, `lastPromptId`, `unloaded`) lives in `watchdog_state.json` alongside `failures`.

The live scripts sit untracked in `C:\AI\ComfyUI-H3`, an upstream ComfyUI clone. Copies are versioned in this repo at `scripts/comfyui/`; keep the two in sync when either changes. The guard's parameters (`-Port`, `-LaunchTask`, `-StateDir`, `-FailuresBeforeRestart`, `-StartupGraceMinutes`, `-HttpTimeoutSec`, `-IdleMinutesBeforeUnload`, `-UnloadThresholdMB`) exist so it can be tested against a dummy listener on a spare port without touching the real ComfyUI.

**A ComfyUI outage now reads "ComfyUI is not answering at <url>. Check that it is running."** The raw error behind it is misleading: `host.docker.internal` resolves to both an IPv4 and an IPv6 address inside the container, and Python reports the IPv6 attempt, so the log shows `[Errno 101] Network is unreachable` rather than a connection refused. That reads like broken Docker networking. Check whether anything is listening on 8188 before investigating the network.

## OpenRouter preset connections

Several OpenRouter presets are wired into chat, all on one connection — `@preset/deep-seek-rp` and `@preset/deep-seek-rpx` (DeepSeek V3.2), `@preset/glmrp` (GLM 5.2), `@preset/mimo-rpx` (MiMo V2.5), `@preset/gemma-rpx` (Gemma 4 31B) and others added through the admin UI. OpenRouter accepts a preset as the model string in the form `@preset/<slug>` or `<provider>/<model>@preset/<slug>`, and OWUI forwards the model string verbatim, stripping only a configured `prefix_id`.

They live on a **second** OpenRouter connection whose `model_ids` list holds nothing but the preset strings. This matters: when a connection's `model_ids` is non-empty, `get_all_models` stops calling `/models` for that connection and synthesises the list from those strings alone (`backend/open_webui/routers/openai.py`). Adding a preset to the existing catalogue connection would collapse OpenRouter down to that one entry. The catalogue connection keeps an empty `model_ids`; the preset connection carries the same base URL and key. New presets are appended to the preset connection's list rather than given a connection of their own.

A model id must appear in `request.app.state.OPENAI_MODELS` or `/chat/completions` returns 404, so a Workspace model whose `base_model_id` is an unregistered preset string will not work by itself.

**This configuration lives only in the config DB**, not in `docker-compose.yaml` or any versioned file — the same exposure as the environment loss described under Deployment. Prefer the admin UI. If you must edit directly: back up `webui.db` with SQLite's backup API, stop the container, edit the single `config` row from a throwaway container mounting the `open-webui` volume, then `docker compose up -d`. Editing while the container is running risks the live in-memory config being written back over the change.

OpenRouter applies request-level fields over preset fields, so OWUI Advanced Params set on these models override whatever the preset specifies — leave them at default. The fork's `character_personality` system-message injection likewise takes precedence over a preset's own system prompt.

## Nano-GPT connection

Nano-GPT (`https://nano-gpt.com/api/v1`) was added on 2026-11-10 as a fallback for when OpenRouter credit runs out. It is OpenAI-compatible and streams reasoning in `delta.reasoning`, which the middleware already reads. Like the OpenRouter connections, it is configured only in the config DB.

- **`prefix_id` is `nano`.** Nano-GPT uses the same `provider/model` ids as OpenRouter (`deepseek/deepseek-v3.2`, `xiaomi/mimo-v2.5`, …). Without a prefix the two connections collide and one hides the other. Its models therefore appear as `nano.<id>`.
- **`model_ids` is pinned.** Nano-GPT's `/models` sometimes takes 8–10 s, and OWUI gives up on a model list at 10 s (`AIOHTTP_CLIENT_TIMEOUT_MODEL_LIST`). When it times out, every `nano.` model disappears until the next refresh, and chats on them fail with 400. A non-empty `model_ids` skips the fetch. Add new models to that list in the admin UI.
- **The key is set to Zero Data Retention only.** Models without a ZDR route, such as `google/gemini-4-argon`, return 403 and are missing from the key's `/models` list, although they appear in the public list. The fix is the key's Data Retention setting at nano-gpt.com/api/keys, not anything in OWUI.

## Verification commands

Run from `C:\\AI\\open-webui-voice-plus` in Git Bash. The repository's `.venv` cannot run the backend tests (it has no FastAPI); they run in a throwaway container made from the image, with no volumes and no network.

```sh
sh scripts/verify.sh                                  # the checkout: assembly check, vitest, backend tests
sh scripts/verify.sh --image open-webui-voice-plus:candidate   # also boots a built image
sh scripts/test_backend.sh test_scheduler_run.py -k error      # backend tests; extra arguments go to pytest
npx vitest run src/lib/utils                          # frontend unit tests
node scripts/dev/compile_svelte.mjs "src/routes/(app)/video/+page.svelte"   # does one Svelte file compile
sh scripts/dev_instance.sh start                      # a second app on 127.0.0.1:3111 with a fake model
sh scripts/dev_instance.sh stop
```

The throwaway instance (`scripts/dev_instance.sh`) runs with `WEBUI_AUTH=false`, an empty database and `scripts/dev/mock_llm.py` as its only model provider (`mock-echo` answers `ECHO: <your message>`). Use it, not the live instance, to try a UI change: it needs no login, spends no API credit and touches no real chat. `sh scripts/dev_instance.sh requests` prints what the fake provider received.

`npm run check` currently reports many unrelated pre-existing diagnostics in files such as RichTextInput and Sidebar; use the targeted Svelte check/output for Video Studio when needed. The Docker build is the important release verification and can take about 1–2 minutes because the base build downloads Pyodide assets.

Useful live checks after deployment:

```powershell
docker inspect open-webui --format '{{.State.Health.Status}}'
Invoke-WebRequest http://127.0.0.1:3000/health
docker exec open-webui python -c "import urllib.request; print(urllib.request.urlopen('http://host.docker.internal:8188/system_stats',timeout=10).status)"
```

The authenticated history smoke test should verify that `/api/v1/videos/history` returns at least one user-owned video with a URL when the account has generated media. Do not print tokens or secret environment values.

## Deployment

**Use `docker compose up -d`.** `docker-compose.yaml` is the source of truth: it pins the image, the external `open-webui` volume, the `E:` bind, the restart policy, and the environment including `WEBUI_SECRET_KEY` and `COMFYUI_VIDEO_TIMEOUT`.

```sh
sh scripts/deploy.sh --dry-run    # prints the plan, changes nothing
sh scripts/deploy.sh
```

`scripts/deploy.sh` tags the running image `open-webui-voice-plus:rollback-<date>-<time>`, builds `:candidate`, runs `scripts/verify.sh --image` on it, waits for ComfyUI's queue to be empty (a redeploy drops video jobs in flight), tags the candidate `:latest`, runs `docker compose up -d`, waits for the health check, and puts the rollback image back if the new one is not healthy. Exit 0 means deployed, 1 means not deployed or rolled back with the old version running, 2 means the rollback failed too. It keeps the five newest `rollback-*` tags. The manual equivalent is:

```powershell
docker build --pull=false -t open-webui-voice-plus:latest .
docker compose up -d
```

### How the image is assembled

The image is upstream Open WebUI 0.8.12, pinned by digest in the `Dockerfile` (`BASE_IMAGE`, `UPSTREAM_REV`), with the frontend rebuilt from `src/` and the backend changed by two scripts:

- `scripts/overlay_backend.py` installs every file under `backend/open_webui/utils/`, `models/` and `routers/` that upstream does not have, plus the upstream files named in its `REPLACED` list (`utils/middleware.py`, `routers/auths.py` and others). **A new fork module needs no Dockerfile line. An edit to any other upstream backend file in this checkout (`main.py`, `config.py`, `utils/filter.py`, `utils/models.py`, `routers/pipelines.py`) is not live** unless it is added to `REPLACED` or made as a patch.
- `scripts/patch_upstream.py` edits upstream's `main.py` and `config.py` in place. Each edit needs an anchor line that occurs exactly once, or the build stops. A new router is one line in its `ROUTERS` table.
- `scripts/check_image.py` is the last build step: the build fails if a patched line is missing, an import between fork and upstream code names something that does not exist, `open_webui.main` does not import, or a fork router is not registered.

`scripts/check_assembly.sh` checks the same things on the host without Docker. To move to a newer upstream base, change both `Dockerfile` args, then run `scripts/check_assembly.sh --write-upstream-list` and `--write-expected`. Upstream is far ahead (0.14.x) and a move is a port, not a merge: the replaced files descend from 0.8.2 to 0.8.10 and there is a one-way chat migration at 0.13.5.

**`docker compose up -d` consumes a container you renamed for rollback.** The safety pattern in the legacy procedure below — rename `open-webui` to `open-webui-rollback` before starting the replacement — does not survive a compose deploy. Compose matches containers by its own project/service labels rather than by name, so it finds the renamed container, reports `Container open-webui-rollback Recreated`, removes it, and creates the new `open-webui`. The rollback is gone before the replacement is proven. Building `:latest` also overwrites the previous image tag, so the old image is no longer addressable either, and rolling back means checking out the previous commit and rebuilding.

For a deploy where you actually want a fallback, tag the running image under a distinct name *before* building:

```powershell
docker tag open-webui-voice-plus:latest open-webui-voice-plus:pre-<date>
docker build --pull=false -t open-webui-voice-plus:latest .
docker compose up -d
```

**Do not rebuild the run command from `docker inspect` of the live container.** That pattern was used for a long stretch of this project and it destroyed the container once: overriding an env var by filtering the flat argument array removed a value string but left its `--env` flag orphaned, which shifted every later argument until Docker read one as an image name. The container had already been removed by then, and the rollback container no longer existed, so the service went down with its entire environment — 40 variables that lived nowhere else — lost. It was recoverable only because `docker-compose.yaml` happened to hold the custom values, `WEBUI_SECRET_KEY` among them, so sessions survived.

Two lasting lessons: the environment must live in a versioned file rather than only inside a running container, and any deploy that removes the current container before the replacement is proven needs a rollback that is verified to exist first.

## Legacy: manual run reconstruction (superseded)

Every code change ends with a rebuild and redeploy; a passing `npm run build` is not the finish line. Build first, then reconstruct the container from the current one’s environment and mounts.

Three things make a naive “preserve everything from `docker inspect`” loop wrong. Read all three before editing the script below.

**Multiline env values.** `IMAGE_PROMPT_GENERATION_PROMPT_TEMPLATE` contains newlines. Passing it as `--env <literal=value>` makes PowerShell/Docker split the value and try to pull an image named `detailed:latest`. Pass any multiline value through the process environment and reference it by name only. Detect these by value rather than hardcoding the one known name, so a second multiline variable does not reintroduce the bug.

**Bind sources are VM paths, not host paths.** `docker inspect` reports binds as `/run/desktop/mnt/host/<drive>/...` (the Docker Desktop VM view). Feeding that straight back into `docker run -v` risks creating a fresh empty directory inside the VM instead of re-binding the real host folder. Translate it back to `<DRIVE>:/...` first.

**The `D:` drive is dead.** `D:` was failing with write errors and the development tree was migrated to `E:`. Stale copies remain on `D:`, so a `D:` path can pass `Test-Path` while being abandoned. Any inherited bind still pointing at `D:` must be remapped to its `E:` equivalent, and the deploy must abort if that equivalent is missing. This is the trap that matters most: the old container carried a `D:` bind for `/app/sweetmail`, and faithfully “preserving the mounts” silently recreated it on every deploy. Verify each bind source exists before starting the container.

```powershell
$ErrorActionPreference = 'Stop'
$current = (docker inspect open-webui | ConvertFrom-Json)[0]
$runArgs = @('run','-d','--name','open-webui','--restart',$current.HostConfig.RestartPolicy.Name,'-p','3000:8080')

foreach ($entry in $current.Config.Env) {
  $name  = $entry.Substring(0, $entry.IndexOf('='))
  $value = $entry.Substring($entry.IndexOf('=') + 1)
  if ($value -match "`n" -or $value -match "`r") {
    Set-Item -Path "env:$name" -Value $value
    $runArgs += @('--env',$name)
  } else {
    $runArgs += @('--env',$entry)
  }
}

foreach ($mount in $current.Mounts) {
  if ($mount.Type -eq 'volume') {
    $runArgs += @('-v',"$($mount.Name):$($mount.Destination)")
    continue
  }
  $source = $mount.Source
  if ($source -match '^/run/desktop/mnt/host/([a-z])/(.*)$') {
    $source = "$($Matches[1].ToUpper()):/$($Matches[2])"
  }
  if ($source -match '^(?i)D:/(.*)$') {
    $candidate = "E:/$($Matches[1])"
    if (-not (Test-Path $candidate)) { throw "Bind $source is on the dead D: drive and $candidate is missing." }
    $source = $candidate
  }
  if (-not (Test-Path $source)) { throw "Bind source $source does not exist." }
  $runArgs += @('-v',"${source}:$($mount.Destination)")
}

docker stop open-webui
docker rename open-webui open-webui-rollback
docker update --restart=no open-webui-rollback
$newId = docker @runArgs open-webui-voice-plus:latest
if ($LASTEXITCODE -ne 0 -or -not $newId) {
  docker rm -f open-webui 2>$null
  docker rename open-webui-rollback open-webui
  docker update --restart=always open-webui
  docker start open-webui
  throw 'New container failed to start; rollback restored.'
}
```

`docker update --restart=no open-webui-rollback` is not optional. The rollback inherits `--restart always`, and Docker restarts `always` containers when the daemon starts back up — a Docker Desktop restart would otherwise race the live container for port 3000.

Wait for health, then run the checks above plus a bind-mount verification, since a broken bind still yields a healthy container:

```powershell
docker exec open-webui sh -c 'ls /app/sweetmail | wc -l'
docker exec open-webui sh -c 'echo ok > /app/sweetmail/.write-test && rm /app/sweetmail/.write-test && echo writable'
```

Keep `open-webui-rollback` until the new container is confirmed healthy and the UI/API are usable. Only then remove it:

```powershell
docker rm open-webui-rollback
```

Never use `docker rm -v` here: the `open-webui` volume contains user data. Plain `docker rm` never touches a named volume, so replacing a just-created container in place is safe. If the new container fails, stop/remove only the failed replacement, rename `open-webui-rollback` back to `open-webui`, restore its restart policy, and start it. Confirm the exact container and mounts with `docker inspect` before any destructive operation.

## Changes on 2026-12-25

A review of the fork's own code, fixed in small tested commits (`git log 30269ec3e..HEAD`). Where each area's logic now lives:

- **Work mode and private chats.** The decisions are pure functions in `src/lib/utils/workMode.ts` (`withoutHidden`, `shouldAnnounce`, `applyPrivateChange`, `refreshDue`); `privacy.ts` holds the store and requests. The root layout asks `shouldAnnounce` before any sound, toast or notification. A private mark reaches the user's other pages as a `chat:private` socket event from `routers/privacy.py`; pages also reload the ids on reconnect and on becoming visible. Still open: the first load fails open if `GET /privacy/chats` fails.
- **Background task prompts and memory.** Task requests (titles, tags, follow-ups, image prompts) go through `run_task_inlet()` in `routers/tasks.py`, which sends an empty filter selection, so the memory pipeline never sees them. `middleware.py` strips `filter_ids` and `terminal_id` after the inlet stages so providers never receive them, and no longer logs chat text.
- **Chat image and video status.** `deferred_media_enabled()` decides both the "Requesting image/video" status and whether generation runs; failures show the backend's reason (`image_failure_status()`, `end_media_status()`). Still open: if title or tag generation raises, generation does not run and the status is left spinning.
- **Scheduled jobs.** A run saves its prompt and a reply placeholder linked both ways into the chat's message tree (`utils/incoming_messages.py`: `append_exchange`, `settle_reply`, `usable_leaf_id`, `heal_chain`), calls the model with a 30-minute limit, writes the answer or the error onto the reply, then emits `chat:message:incoming`. Runs are serial per chat and a job never runs twice at once. Form rules are in `utils/schedule_rules.py` (`clean_job_fields` refuses with a 400 and a sentence; `runs_on` decides firing days and is deliberately more lenient). `POST /scheduled-jobs/{id}/enabled` toggles without re-checking the other fields.
- **Video Studio.** Pure logic is in tested modules under `src/lib/utils/videoStudio/` (queue following, clip mode, job ids, sent briefs, prompt-model persistence, reference sheet) and `voiceCasting.ts` (voice pruning no longer deletes dialogue). In the page, `sceneCharacters` and `sceneVoices` are derived from `sceneRoster` and the attached pictures and must never be assigned; they are used only in reference mode, through `sheetInUse` and `voicesInUse`.
- **Voice mode (call screen v1.3.1).** The Whisper noise filter is `src/lib/utils/whisperHallucination.ts` with tables of sentences that must pass and noise that must be dropped; change the tables with the rule. The playback loop's decision is `nextSpeechStep` in `src/lib/utils/speechQueue.ts`. The overlay guards itself with `active()`, pauses the recorder while muted and releases its wake lock on close. Not tried with a microphone: mute mid-utterance on iPhone Safari. Still open: a recorder can be orphaned after a manual send; an interrupt while the next sentence is being fetched does not cancel the queue; `Chat.svelte` sends no `chat:finish` for a failed or cancelled reply.
- **Video backend.** The ComfyUI client (`utils/videos/comfyui.py`) has `queue_prompt`, `wait_for_output`, `download_output`, `cancel_prompt` and `free_memory`, shared by clips and portraits. Its errors are plain sentences (`ComfyUIUnavailableError`, `ComfyUIVideoTimeout`). The wait survives four failed polls in a row, fails at once on an interrupted, errored or empty run, and gives a prompt up as lost after three `/queue` checks that do not list it (a ComfyUI restart). In `routers/videos.py` the history reads four columns through `_iter_user_file_rows` and `_history_item`, with `mode` from `_derive_mode`; file types come from explicit tables. `DELETE /generations/jobs/{id}?interrupt=true` stops a rendering clip; the page does not send it yet, and without the flag a running job still answers 409. In `models/video_characters.py`, `attach()` places a profile after the last one and `get_for_chat` skips an attached entry whose kind is outfit. Still open: a cancel request recorded before a real failure shows the job as cancelled; the start-up migration deletes chat links to entries of kind outfit, so a profile switched to Outfit by mistake loses its place at the next restart; ComfyUI keeps its own copy of every render and reference, which Open WebUI cannot delete.
- **Game Master backend.** In `utils/game_master.py` an entering NPC counts as arrived once a reply has been written under the entry that asked for it (`state_as_of`, `replies_written_under`), not only after the next turn pass; server-injected messages and empty replies do not count. `_note_introduces` and `_held_back` decide whether a note asks for an introduction ("do not introduce X yet" does not, "do not postpone introducing X" does); the phrasing tables are in `test_game_master.py`, so change them with the rule. All model calls go through `_complete`, with limits of 30, 15 and 10 minutes for a plan, table talk and a portrait prompt. Plan fields are read leniently (`_names`, `_resolve_id`, status normalising, non-finite numbers as null) and provider errors are journalled in the provider's words, cut to 500 characters. `models/game_master.py` marks portraits left queued or running as failed at start-up (`fail_interrupted_portraits`); a pass that only renames an NPC renames the portrait row, and automatic portraits never queue over an uploaded one. At the 20-NPC and 8-milestone limits, NPCs in the scene and the current milestone are spared (`_trim`). Tests: `test_gm_runtime.py` (fakes, no database) and `test_game_master_model.py` (real SQL). Still open: a reply stopped half-way cannot be told from a finished one, so its NPC counts as arrived; an uploaded portrait stops being shown if the GM renames the NPC and rewords their look in the same plan; `GameMasterPlan.svelte` assumes `known_by` is a list; `docs/game-master-design.md` does not describe any of this yet.
- **Image router.** In `routers/images.py`, backend failures are read by `_upstream_error_detail()` and always leave as `HTTPException(400, "[ERROR: reason]")`, which `image_failure_status()` in `middleware.py` unwraps for the chat status; the response body is read for a reason only when the answer was an error. The Automatic1111 checkpoint probe, `set_image_model` on a settings save and `verify_url` run in `asyncio.to_thread`, so the app no longer freezes while Forge starts. Timeouts are unchanged (120 s, txt2img 180 s), and the probe for Default-model images is deliberately kept. On the admin Images page, Additional Parameters go through `parseJsonObject` and 422 details through `validationErrorText` (`src/lib/utils/jsonParams.ts`). Still open: a cold start with a picked model can still time out at 180 s while Forge finishes the image.
- **Memory toggle.** `scripts/patch_pipeline_filter_toggle.py` is the only implementation of the server-side toggle. A toggleable pipeline filter runs only when the request's `filter_ids` is a list naming it; a request with no selection (a task prompt, a scheduled job, an outside client of the completed-chat endpoint) switches nothing on. The chat path always sends a list: `middleware.py` puts the chat's selection on the inlet payload and the browser sends it with the completed-chat request. The checkout's `backend/open_webui/routers/pipelines.py` is that script's output over the fork base and is not installed in the image. `test_patch_pipeline_filter_toggle.py` runs the patched inlet and outlet from upstream's own file. After any change to the script, run `scripts/check_assembly.sh --write-expected` and rebuild.
- **Memories page.** `routers/memory_browser.py::_run` turns every store failure into an HTTP answer with a sentence in `detail`, and `src/lib/apis/memorybrowser/index.ts` (`errorMessage`, `request`) always throws a string. A full "Re-link characters" starts from the stored links (`MemoryCharacterIndex.links()`, `attribute(previous=...)`): a recorded memory stays with the chat it was first linked to, and links from deleted chats are kept. The cost is that Re-link no longer corrects a wrong first link of a text that appears in two chats. Search is limited to `MAX_QUERY_WORDS = 50` and ordering has a rowid tie-break.
- **Scheduled jobs page.** The form's rules live in `src/lib/utils/jobSchedule.ts`: `firingDays` mirrors the server's `runs_on`, `checkJobForm` mirrors `clean_job_fields` and returns either the fields to send or the first problem as a sentence, and `scheduleSummary` writes the row text. The server remains the authority. `src/lib/apis/scheduled-jobs/index.ts` has one `request()` that always throws a string, through `apiErrorText(err, fallback?)` in `src/lib/utils/apiError.ts`, the general "one sentence from whatever a fetch helper threw" function other pages can adopt. In `ScheduledJobs.svelte` the row toggle is deliberately a hand-rolled `role="switch"` button (the common Switch flips itself before the request answers), and an open editor or delete dialog closes when work mode hides its chat. Still open: a job whose model no longer exists shows nothing selected in the model picker and can be saved unchanged.
- **Character library and picker.** Reference uploads skip file processing (`uploadFile(..., null, false)`), so a voice attaches without waiting for speech-to-text. The picker (`Controls/VideoCharacters.svelte`) reloads silently behind a sequence guard, keeps half-typed "Currently wearing" text in `stateDrafts`, and re-reads the roster when the pending-pick buffer empties. Per-card and per-row busy state is held in Sets. Pure logic lives in `src/lib/utils/characterStateText.ts` (the clothing tracker's transcript cleaning, answer parsing, change resolution and the overtaken-change check) and `src/lib/utils/characterDescription.ts` (description and vision prompts, Appearance splitting, budget, copy naming); `characterState.ts` keeps only the request flow. The tracker's prompt wording is unchanged.
- **Game Master panels.** View logic and the client mirror of the server's lookups live in `src/lib/utils/gameMaster.ts`; the Plan and Cast panels draw from `planView` and `castView`, so a loosely shaped plan stored by an older version cannot break them, and anything unreadable falls to the covered (spoiler-safe) state. Requests are sequenced by `createStatusGate`, and every panel is tied to the chat on screen, so a chat switch empties them at once. `src/lib/apis/gamemaster/index.ts` always throws a sentence. A portrait upload skips file processing. Still open: an NPC renamed and reworded in one plan shows "No portrait" in the Cast until redrawn or uploaded again, though the server still counts the old upload.
- **Chat page.** Artifact detection is `collectArtifactContents` in `src/lib/utils/artifacts.ts`: it keeps each message's artifacts in a WeakMap until its text changes, and `Chat.svelte` still sets the store every frame. `gameMasterTalkRequest` is `{ chatId, text }` and is cleared by New Chat. `flushPendingCharacters` attaches one by one and bumps `characterStateVersion`; `flushPendingGameMaster` bumps `gameMasterVersion`. `continueResponse` finds the model before marking the message unfinished. The address of a newly created chat is written with `window.history.state`, so Back and Forward work on it (inside `initChatHandler`, `history` is the message tree, not the browser's). Still open: `Chat.svelte` sends no `chat:finish` for a failed, cancelled or stopped reply, so the call overlay can stay on "speaking"; `background_tasks_handler` in `middleware.py` leaves "Requesting image/video" spinning if follow-up, title or tag generation raises; Regenerate is still offered on incoming messages (hiding it needs the keyboard shortcut in `(app)/+layout.svelte` handled); `Navbar.svelte` and `initNewChat` still call `replaceState` with the wrong state.
- **Message rendering.** The chat's markdown extensions are registered once per page by `src/lib/utils/marked/setup.ts` (`setupMarked`, called from `Markdown.svelte`; `setupMarkedForCopy` for a formatted copy). Add new extensions there, never with `marked.use` in a component: `marked.use` only ever adds, and registering per message made every parse slower the longer the page stayed open. `setup.test.ts` pins the tokens a set of sample messages parse into; a changed digest means messages render differently. `AudioQueue` revokes the blob URLs it is given. `readingPosition.ts` has tests, with `findWordRun` as its matching core. `src/lib/utils/memoryFilter.ts` holds the memory pipeline's id, and the input bar shows a display-only marker while Memory is on for the chat.
- **Interface text.** `src/lib/i18n/keys.test.ts` fails when a literal `i18n.t('...')` key would be cut by i18next (a single word ending in `:`, or a `.` before any space).

The audit behind this found more than was fixed. Not started: the README.

## Known limitations and next work

- Reference mode currently supports images only. The underlying node also supports reference video and audio, but those upload and loader paths are not exposed in Video Studio yet.
- Active job status survives browser suspension but not an OWUI container restart; completed MP4s remain persistent. A durable database/Redis job table would remove this limitation.
- Uploaded source frames are used by the workflow but are not persisted as OWUI files for later re-editing.
- Prompt drafting intentionally sends image metadata, never image bytes, to the selected chat model.
- Add/expand mocked router tests and a stable authenticated history test if changing metadata or access control.
- Keep regular chat on the text-only pipeline unless the product requirement explicitly changes.
- The history list contains adult content beyond the most recent few items. Do not open, render, or inspect history media when working on this page; change the code and let the user verify visually.
- The generation response has no `id`, so the current video is deduplicated against the refreshed history by `url`. Give the response an `id` if a sturdier key is ever needed.
- Continuation captures the final frame in the browser and re-uploads it as a PNG data URL, so each link in a chain is re-encoded. A backend ffmpeg extraction would avoid the round trip and the generation loss if chains get long.
- Continuation chains are not recorded anywhere. Nothing in the stored metadata links a clip to the one it continues from, so a multi-clip sequence cannot be reassembled after a reload. Add a `continued_from` file ID to the generation metadata if stitching or sequence views are ever wanted.

## Safe working rules for Claude

Start each session with `git status --short --branch`, inspect existing local changes, and read the relevant current code before patching. Prefer `apply_patch`; if Windows ACLs reject it with “apply deny-read ACLs”, use a carefully scoped `git apply --recount --ignore-whitespace -` fallback. Do not reset hard, overwrite user changes, expose secrets, or modify the unrelated PaperRound workspace. Commit only intentional changes with a descriptive message, and deploy only after the focused tests and Docker build pass.

