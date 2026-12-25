# Upstream sync feasibility: this fork against Open WebUI main

This is the owner's plan for a future sync with upstream. It is an assessment, not a description of work done: how far behind the fork is, what a sync would collide with, and a staged way to do it.

It was measured just before the build rework of 2026-12-25, at fork commit `624f3424b` (149 commits ahead of base; four further commits landed during the measurement, one of them a line-ending normalisation) against upstream `8f8ff29b4` (2026-12-18). Upstream was fetched into the local ref `refs/upstream/main`. Merge simulations were run with `git merge-tree` writing into a throwaway object directory, so they added nothing to the repository.

## Status since this was measured

The numbers and tables below are as measured. Later on 2026-12-25 the build was reworked, which settles some of what sections 2, 4 and 7 describe. Where a section is affected, a note beginning "Since then" says how.

- Stage 0 of the recommended strategy (section 7) is done. The base image is pinned by digest in the `Dockerfile`, and the build stops if the base reports another upstream revision.
- The `Dockerfile` no longer copies backend files or runs `sed`. `scripts/overlay_backend.py` installs the fork's own modules and the six replaced upstream files (its `REPLACED` list holds the same six files section 2.2 lists), and appends the `has_tool_server_access` stub. `scripts/patch_upstream.py` makes the edits to `main.py` and `config.py`; every anchor must occur exactly once or the build fails.
- `scripts/check_image.py` runs as the last build step and `scripts/check_assembly.sh` runs the same checks on the host. Between them they cover the anchor checks proposed in section 8. Listing the replaced files whose upstream ancestor differs from the image's copy is not automated.
- The fork has more tests than the counts quoted below: 34 backend test files and 33 frontend test files on 2026-12-25.
- Nothing in stages 1 and 2 has been started.

## 1. Headline

- **Upstream is at 0.14.3** (`package.json` at `refs/upstream/main`). The fork's source base is 0.8.10 (`e4e69a10e`, 2026-03-09).
- **6,705 commits behind** (6,661 non-merge), spanning 33 releases: 0.8.11, 0.8.12, 0.9.0-0.9.6, 0.10.0-0.10.2, 0.11.0-0.11.4, 0.12.0-0.12.5, 0.13.0-0.13.5, 0.14.0-0.14.3.
- Upstream diff since base: 1,697 files, +760,010 / -225,074 lines. `src/` grew from 10.7 MB to 42.9 MB (549 to 965 Svelte files); `backend/` changed in 461 files.
- **This is not a merge or a rebase. It is a port.** A simulated merge conflicts in 47 of the 53 upstream files the fork modified, with 228 conflict blocks, and the cleanly-merging remainder would not run either, because the architecture underneath the fork's hooks changed (async data layer, new config system, cookie sessions, per-message chat storage, native video generation occupying the fork's paths).
- **None of this is work to do unattended**, except the small hardening items (Stage 0 in section 7).

## 2. Three findings that matter before any sync

### 2.1 The running backend is 0.8.12, not 0.8.10, and the base tag floats

The Dockerfile starts `FROM ghcr.io/open-webui/open-webui:main`. The locally cached image is:

- digest `sha256:b8095f79a6a8ffad8f830bdacc9b5b0aef805689b31bca0b065cc2424d3cfaeb`
- revision label `9bd84258d` = upstream **0.8.12** (2026-03-27), 244 commits after the fork's source base.

So the live service is: frontend built from 0.8.10 + fork, on a 0.8.12 backend, with 0.8.x-era backend files overlaid. It only stays on 0.8.12 because every documented build uses `--pull=false`. A `docker pull`, an image prune, a rebuild on another machine, or a build without that flag moves the base to 0.14.x. The fork history already records this happening once ("fix: restore container startup after upstream base image divergence", 2026-04-07).

If that happens today the build **fails loudly** at the first assertion (`grep -q 'COMFYUI_VIDEO_TIMEOUT'` after the `ENABLE_IMAGE_GENERATION = PersistentConfig` sed, Dockerfile line 37-38), so a broken image would not be deployed. But the fork could not be rebuilt at all until the base is pinned.

Since then: the `Dockerfile` names the base by the digest above, so a pull or a build on another machine gets the same image, and a revision check stops the build on any other base.

### 2.2 The overlay reverts upstream fixes that the image already contains

The Dockerfile COPYs whole files over the image's copies. Those files come from older upstream versions than the image:

| Overlaid file                           | Real upstream ancestor of the fork's copy                                                                                  | What the overlay discards from the 0.8.12 image                                                                                                                                       |
| --------------------------------------- | -------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `utils/middleware.py`                   | closest match is upstream `f1053d94c` (**0.8.2**, 2026-02-16; 50 differing lines from the fork's first commit of the file) | every middleware change from 0.8.3 to 0.8.12 (upstream changed +2,116/-1,930 lines in that span)                                                                                      |
| `utils/task.py`                         | upstream `f376d4f37` (2026-02-11, 4 differing lines)                                                                       | 0.8.3-0.8.12 changes                                                                                                                                                                  |
| `utils/tools.py`                        | identical to 0.8.10                                                                                                        | "refac: safer tool server handling" (2026-03-11) and later; about 895 tokens of upstream additions                                                                                    |
| `routers/auths.py`                      | 0.8.10 + 8 fork lines                                                                                                      | `fix: new password validation` (0.8.11 validates `form_data.new_password`; the overlaid copy validates the wrong field), `WEBUI_AUTH_TRUSTED_ROLE_HEADER`, permission-check refactors |
| `routers/images.py`, `routers/tasks.py` | 0.8.10 + fork                                                                                                              | small 0.8.11/0.8.12 changes                                                                                                                                                           |

The `has_tool_server_access` stub appended to `tools.py` in the Dockerfile exists only because the 0.8.2-era `middleware.py` calls a function that upstream removed on 2026-02-27. It is in none of 0.8.10, 0.8.12 or main.

The good news inside this: the fork's **real** change to `middleware.py`, measured against its true 0.8.2 ancestor, is **+366 / -8 lines**, almost entirely additive. The `425/391` figure against 0.8.10 is mostly upstream code the fork never had.

Since then: the same six files are replaced, now by `scripts/overlay_backend.py` instead of `COPY` lines, and the stub is appended by that script. What the overlay discards is unchanged. `middleware.py` and the other replaced files were edited further on 2026-12-25, so the line counts above have moved.

### 2.3 Two fork edits in the repo are not deployed

`backend/open_webui/utils/filter.py` (+5/-1) and `backend/open_webui/utils/models.py` (+21/-1) carry the fork's "toggleable external pipeline filter" logic, but the Dockerfile does not COPY either file, so the image's upstream versions run. (`main.py`, `config.py` and `pipelines.py` in the repo are also not live, by design: they are applied as sed/python patches.) Whether the Memory toggle still appears correctly without the `models.py` edit should be checked; it is noted here because any sync has to decide whether those edits are real requirements.

Since then: both edits are still in the checkout and still not installed; `scripts/check_assembly.sh` lists them on every run. The server-side toggle is implemented only by `scripts/patch_pipeline_filter_toggle.py`.

## 3. What upstream changed in the files the fork touches

`git diff --numstat e4e69a10e refs/upstream/main`, with the fork's own delta (`-w --ignore-cr-at-eol`) alongside. "Blocks" is the number of conflict hunks in the simulated merge.

### Backend

| File                   | Fork +/-              | Upstream +/-                                                 | Lines base -> main | Blocks | Live?        |
| ---------------------- | --------------------- | ------------------------------------------------------------ | ------------------ | ------ | ------------ |
| `utils/middleware.py`  | 425/391 (true: 366/8) | 5,447/3,020                                                  | 4,876 -> 7,303     | 49     | COPY         |
| `routers/images.py`    | 86/8                  | 950/786                                                      | 1,164 -> 1,328     | 9      | COPY         |
| `main.py`              | 14/0                  | 2,671/1,958                                                  | 2,648 -> 3,361     | 5      | sed          |
| `routers/auths.py`     | 8/1                   | 1,312/731                                                    | 1,384 -> 1,965     | 4      | COPY         |
| `utils/task.py`        | 20/100                | 195/175                                                      | 431 -> 451         | 3      | COPY         |
| `routers/pipelines.py` | 19/3                  | 217/192                                                      | 540 -> 565         | 3      | python patch |
| `config.py`            | 30/0                  | 2,772/3,449                                                  | 4,315 -> 3,638     | 2      | sed          |
| `routers/tasks.py`     | 2/1                   | 455/687                                                      | 764 -> 532         | 1      | COPY         |
| `utils/filter.py`      | 5/1                   | 212/96                                                       | 138 -> 254         | 1      | not deployed |
| `utils/models.py`      | 21/1                  | 406/281                                                      | 487 -> 612         | 1      | not deployed |
| `utils/tools.py`       | none                  | 1,799/638                                                    | 1,332 -> 2,493     | -      | COPY + stub  |
| `routers/audio.py`     | none (patched)        | **deleted**, now `routers/audio/__init__.py` + `realtime.py` | -                  | -      | python patch |

### Frontend (the whole frontend is live)

| File                                                                                                                                                                                                      | Fork +/- | Upstream +/-         | Lines base -> main | Blocks        |
| --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------- | -------------------- | ------------------ | ------------- |
| `chat/Chat.svelte`                                                                                                                                                                                        | 418/46   | 5,889/1,350          | 2,945 -> 7,484     | 34            |
| `chat/MessageInput/CallOverlay.svelte`                                                                                                                                                                    | 770/574  | 553/204              | 996 -> 1,345       | 26            |
| `chat/MessageInput.svelte`                                                                                                                                                                                | 129/1    | 1,726/426            | 1,985 -> 3,285     | 11            |
| `admin/Settings/Images.svelte`                                                                                                                                                                            | 663/281  | 210/1,219            | 1,288 -> 279       | 10            |
| `chat/Messages/ResponseMessage.svelte`                                                                                                                                                                    | 392/34   | 820/457              | 1,483 -> 1,846     | 6             |
| `layout/Sidebar.svelte`                                                                                                                                                                                   | 122/6    | 2,115/929            | 1,452 -> 2,638     | 6             |
| `chat/Messages.svelte`                                                                                                                                                                                    | 20/7     | 185/95               | 506 -> 596         | 5             |
| `stores/index.ts`                                                                                                                                                                                         | 65/1     | 454/43               | 309 -> 720         | 4             |
| `utils/audio.ts`                                                                                                                                                                                          | 49/3     | 187/32               | 73 -> 228          | 4             |
| `chat/Settings/General.svelte`                                                                                                                                                                            | 24/0     | 156/295              | 335 -> 196         | 4             |
| `chat/MessageInput/IntegrationsMenu.svelte`                                                                                                                                                               | 102/0    | 1,006/291            | 412 -> 1,127       | 3             |
| `chat/Controls/Controls.svelte`                                                                                                                                                                           | 96/1     | 48/29                | 140 -> 159         | 3             |
| `chat/Placeholder/FolderPlaceholder.svelte`                                                                                                                                                               | 8/1      | 2,070/70             | 111 -> 2,111       | 2             |
| `chat/Placeholder.svelte`                                                                                                                                                                                 | 12/0     | 344/136              | 253 -> 461         | 2             |
| `layout/SearchModal.svelte`                                                                                                                                                                               | 8/4      | 745/394              | 456 -> 807         | 2             |
| `layout/Sidebar/RecursiveFolder.svelte`                                                                                                                                                                   | 3/2      | 756/201              | 701 -> 1,256       | 2             |
| `layout/Sidebar/ChatMenu.svelte`                                                                                                                                                                          | 30/1     | 225/296              | 461 -> 390         | 2             |
| `routes/(app)/+layout.svelte`                                                                                                                                                                             | 3/0      | 409/268              | 506 -> 647         | 2             |
| `chat/MessageInput/InputMenu/Chats.svelte`                                                                                                                                                                | 2/2      | 132/60               | 125 -> 197         | 2             |
| `routes/+layout.svelte`                                                                                                                                                                                   | 13/1     | 765/354              | 1,008 -> 1,419     | 1             |
| `routes/(app)/workspace/+layout.svelte`                                                                                                                                                                   | 11/0     | 2/158                | 161 -> 5           | 1             |
| `utils/index.ts`                                                                                                                                                                                          | 34/0     | 1,244/240            | 1,801 -> 2,805     | 0 (merges)    |
| `apis/index.ts`                                                                                                                                                                                           | 2/0      | 207/541              | 1,714 -> 1,380     | 1             |
| `admin/Settings/General.svelte`                                                                                                                                                                           | 7/0      | 184/808              | 888 -> 264         | 1             |
| `chat/Settings/Account.svelte`                                                                                                                                                                            | 4/0      | 707/329              | 442 -> 820         | 1             |
| `apis/images/index.ts`, `constants.ts`, `svelte.config.js`, `FollowUps.svelte`, `TextToken.svelte`, `CodespanToken.svelte`, `Message.svelte`, `MultiResponseMessages.svelte`, `AddConnectionModal.svelte` | small    | small to moderate    |                    | 0-1 each      |
| `chat/ChatControls.svelte`                                                                                                                                                                                | 44/2     | **deleted upstream** |                    | modify/delete |
| `chat/Settings/Interface.svelte`                                                                                                                                                                          | 42/0     | **deleted upstream** |                    | modify/delete |
| `layout/ArchivedChatsModal.svelte`                                                                                                                                                                        | 3/1      | **deleted upstream** |                    | modify/delete |

### Path collisions: upstream added files where the fork already has its own

| Path                                                                                                            | Fork's                                                  | Upstream's                                                                                                          |
| --------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------- |
| `backend/open_webui/routers/videos.py`                                                                          | MiniMax H3 / ComfyUI studio router with in-memory queue | native video generation (0.13.4): OpenAI-compatible and ComfyUI "video connections", `generate_video` built-in tool |
| `backend/open_webui/utils/videos/`                                                                              | `comfyui.py`, `portrait.py`, `scene_cast.py`            | `connections.py`                                                                                                    |
| `src/lib/apis/videos/index.ts`                                                                                  | studio API client                                       | upstream video config/generation client                                                                             |
| `src/lib/components/icons/VideoCamera.svelte`                                                                   | icon                                                    | icon                                                                                                                |
| API prefix `/api/v1/videos`, `'enable_video_generation'` in `/api/config`, config key `video_generation.enable` | fork                                                    | upstream, same names                                                                                                |

The fork's video feature must be renamed (router module, API prefix, util package, API client, config keys) before it can coexist with upstream's. The stored `video_generation.enable` value would otherwise switch on upstream's feature after an upgrade.

### Fork-owned code that carries over

34 added frontend files (8,690 lines), 22 added backend modules (6,983 lines), 13 backend test files (2,349 lines), 6 frontend test files. These do not conflict textually. All `$lib/...` module paths imported by the fork's added frontend files still exist upstream. The upstream symbols the added backend modules import still exist, with these exceptions:

- `open_webui.tasks` (used by `routers/incoming_messages.py` for `has_active_tasks`) is **gone**; upstream replaced tasks with "runs" (`/api/v1/runs`).
- `open_webui.routers.videos` internals (`_check_video_access`, `_upload_video`, `enqueue_comfyui_job`, imported by `utils/game_master.py`) resolve to upstream's different module at that path.
- Every model method the fork calls is now `async def` upstream (it was sync at 0.8.10): `Chats.get_chat_by_id_and_user_id` (7 call sites), `Chats.get_messages_map_by_chat_id` (4), `Chats.upsert_message_to_chat_by_id_and_message_id` (2), `Chats.insert_new_chat`, `Chats.update_chat_by_id`, `Chats.insert_chat_files`, `Files.get_file_by_id` (3), `Files.get_files_by_user_id`, `Users.get_user_by_id`, `ChatMessages.upsert_message`. About 23 call sites need `await` and an async caller. A missed one does not raise; it returns a truthy coroutine.
- `request.app.state.config.X` no longer exists anywhere upstream (0 occurrences). The fork reads 5 values that way (`ENABLE_VIDEO_GENERATION`, `COMFYUI_VIDEO_BASE_URL`, `COMFYUI_VIDEO_API_KEY`, `COMFYUI_VIDEO_TIMEOUT`, `USER_PERMISSIONS`). Upstream reads config with `await Config.get('key')` / `Config.get_many(...)` and registers defaults in a `DEFAULT_CONFIG` dict.
- Sync `get_db`, `Base` and `engine` are still present in `internal/db.py`, so the fork's own tables (`gm_session`, `gm_journal`, `gm_portrait`, `private_chat`, `scheduled_job`, `video_character`, `video_chat_character`) can keep their sync sessions and `__table__.create(checkfirst=True)` bootstrap. None of those table names is used upstream.
- 677 uses of `localStorage.token` in the fork's `src/`; upstream has **zero** (see 5.2).

## 4. Dockerfile sed anchors and patch-script anchors

Occurrence counts in the file each anchor targets. The Dockerfile works today because every anchor has exactly one match in the 0.8.12 image.

Since then: the twelve anchors are applied by `scripts/patch_upstream.py`, which stops unless each one occurs exactly once, so the last column describes the `Dockerfile` as it was when measured. The counts against upstream main still say which anchors a port has to replace.

| #   | Target    | Anchor                                                                        | 0.8.12 image | upstream main                                                        | Asserted in Dockerfile? |
| --- | --------- | ----------------------------------------------------------------------------- | ------------ | -------------------------------------------------------------------- | ----------------------- |
| 1   | main.py   | `    RESPONSE_WATERMARK,` (import list)                                       | 1            | **0**                                                                | no                      |
| 2   | main.py   | `app.state.config.RESPONSE_WATERMARK = RESPONSE_WATERMARK`                    | 1            | **0**                                                                | no                      |
| 3   | config.py | `RESPONSE_WATERMARK = PersistentConfig`                                       | 1            | **0**                                                                | no                      |
| 4   | config.py | `ENABLE_IMAGE_GENERATION = PersistentConfig`                                  | 1            | **0**                                                                | yes (build stops here)  |
| 5   | main.py   | `    images,` (router import)                                                 | 1            | 1                                                                    | -                       |
| 6   | main.py   | `    IMAGE_STEPS,`                                                            | 1            | **0**                                                                | -                       |
| 7   | main.py   | `app.state.config.COMFYUI_WORKFLOW_NODES = COMFYUI_WORKFLOW_NODES`            | 1            | **0**                                                                | -                       |
| 8   | main.py   | `app.include_router(images.router, prefix='/api/v1/images', tags=['images'])` | 1            | 1                                                                    | -                       |
| 9   | main.py   | `'enable_image_generation': app.state.config.ENABLE_IMAGE_GENERATION,`        | 1            | **0**                                                                | yes                     |
| 10  | main.py   | `from open_webui.routers import (`                                            | 1            | 1                                                                    | no                      |
| 11  | main.py   | `app.include_router(tasks.router, prefix='/api/v1/tasks', tags=['tasks'])`    | 1            | 1 (but it is now a different feature, see 5.2)                       | no                      |
| 12  | main.py   | `asyncio.create_task(periodic_usage_pool_cleanup())`                          | 1            | 1 (now the right-hand side of an assignment; the splice still lands) | no                      |

Seven of twelve anchors are gone upstream. `config.py` no longer contains `PersistentConfig(` at all (343 occurrences in 0.8.12, 0 on main): settings are plain `os.getenv` module constants plus a `DEFAULT_CONFIG` mapping, stored through an async `Config` model.

Two traps for anyone who tries to "just fix the anchors":

- Upstream main.py already contains `    videos,`, `include_router(videos.router` and `'enable_video_generation'`. The Dockerfile's assertions for the fork's video registration would therefore **pass falsely**, and the chained privacy / game_master / memory_browser / incoming_messages steps (each anchored on the previous step's line) would attach themselves to upstream's own video lines.
- Six sed steps have no assertion (rows 1-3 and 10-12). They work today; on a moved layout they would do nothing, silently.

Since then: the second trap is closed, because a missing anchor now fails the build. For the first, `scripts/check_image.py` requires each line the patch adds to be present exactly once, which a second `    videos,` line would fail; that has not been tried against upstream main.

Patch scripts, dry-run against scratch copies of each version's file:

| Script                                    | 0.8.12 image           | upstream main                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| ----------------------------------------- | ---------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `scripts/patch_pipeline_filter_toggle.py` | applies (2 call sites) | **applies cleanly, and would be silently ineffective.** The injected `_is_toggleable_pipeline` calls `Models.get_model_by_id(...)`, which is now `async def`. The un-awaited coroutine has no `meta`, so the function always returns False and every pipeline filter runs whatever the chat's toggles say. The build-time `grep -q '_is_toggleable_pipeline'` would pass. The persistent-memory filter's own `filter_ids` check would then be the only thing keeping memory opt-in. |
| `scripts/patch_empty_recording.py`        | applies (1 match)      | **fails loudly**: `routers/audio.py` no longer exists, and in `routers/audio/__init__.py` the pattern matches 0 times. Not needed any more: upstream now raises a 400 ("Audio conversion failed. The audio file may be corrupted or empty.") when conversion returns nothing. This patch can be retired at sync time.                                                                                                                                                               |

## 5. Changelog since 0.8.10: what bites this fork

### 5.1 Security

- 17 of the 33 releases carry a "Security Advisory" entry (0.9.6, 0.10.0, 0.10.2, 0.11.0, 0.11.1, 0.11.2, 0.11.4, 0.12.0, 0.12.4, 0.12.5, 0.13.0, 0.13.1, 0.13.5, 0.14.0-0.14.3). From 0.12.4 on the fixes are **deliberately not listed** in the changelog pending CVE assignment, so the changelog cannot tell us what the fork is missing.
- Enumerated fixes before that include: model access-control bypass, collaborative-document authorization, password-change validation (0.8.11); terminal server connection security (0.8.12); model description XSS, LDAP empty-password rejection, IPv6 SSRF blocking (0.9.0); Brotli CVE-2025-6176 (0.9.2); redirect-based SSRF in web and image URL fetching, URL-parser SSRF bypass, iframe CSP, profile-image MIME allowlist (0.9.5); cross-user retrieval collection access, terminal-proxy and cache-file path traversal, chat file attachment access checks, SVG script injection in model profile images, **diagram rendering script injection**, reduced unauthenticated `/api/config` exposure (0.9.6); sandboxed client-side Python, unauthenticated presence events, frontend dependency security updates (0.10.0); file-upload parsing library update (0.11.0).
- Relevance to a single-admin deployment: the cross-user and multi-tenant items do not apply. The ones that do are those reachable through model output or fetched content (script injection in rendered diagrams and SVGs, SSRF through web loading and image URLs) and dependency CVEs. `docker-compose.yaml` publishes port 3000 on all interfaces and the app is used from a phone, so "local only" should not be assumed.
- Separately from upstream drift, the overlay itself reverts the 0.8.11 password-validation fix and the 0.8.11/0.8.12 tool-server hardening (section 2.2). That can be fixed without any upgrade.

### 5.2 Breaking changes that hit the fork

| Version        | Change                                                                                                                                                                                                           | Effect on the fork                                                                                                                                                                                                                                                                                                   |
| -------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 0.9.0          | Backend moved to async database and model signatures; plugins need async migration                                                                                                                               | all fork routers and utils calling `Chats`/`Files`/`Users` must be converted (section 3)                                                                                                                                                                                                                             |
| 0.9.0          | SQLite WAL on by default                                                                                                                                                                                         | fork tables use the same engine; harmless, but DB copies must include `-wal`/`-shm` files                                                                                                                                                                                                                            |
| 0.9.3          | Sign-out requires POST                                                                                                                                                                                           | old frontend against new backend breaks                                                                                                                                                                                                                                                                              |
| 0.9.6          | `WEBUI_SECRET_KEY` hard requirement                                                                                                                                                                              | already set through `.env`                                                                                                                                                                                                                                                                                           |
| 0.10.0         | Native tool calling is the default; old mode renamed "Legacy"                                                                                                                                                    | changes how the fork's injected system context and image/video handlers interact with tool calls                                                                                                                                                                                                                     |
| 0.11.0         | Admin settings moved into the settings window; archived chats moved to settings                                                                                                                                  | fork edits to `admin/Settings/General.svelte`, `Images.svelte`, `ArchivedChatsModal.svelte` need new homes                                                                                                                                                                                                           |
| 0.11.1         | A streaming reply is held outside the database and written once at the end                                                                                                                                       | affects incoming-messages and Game Master code that reads or writes a chat mid-stream                                                                                                                                                                                                                                |
| 0.11.4, 0.13.4 | **Image settings become "image connections"**; `IMAGE_GENERATION_ENGINE`, `COMFYUI_BASE_URL` etc. no longer read; API image requests must name one of the caller's image models; connection-check endpoint moved | the fork's image model selector, regenerate-image and prompt-metadata work in `routers/images.py`, `Images.svelte`, `apis/images` targets an API that no longer exists; upstream now ships "several image models" natively, so part of the fork feature can be dropped                                               |
| 0.12.0         | Realtime voice calls, avatars; `CallOverlay.svelte` and the audio router restructured                                                                                                                            | the fork's rewritten CallOverlay (adaptive threshold, mute, hallucination filter, push-to-talk, iOS fixes) has to be re-applied to a very different component; upstream has no push-to-talk                                                                                                                          |
| 0.12.4         | Docker image is Python 3.12 on Debian 13 (was 3.11 / Debian 12)                                                                                                                                                  | fork modules must run on 3.12                                                                                                                                                                                                                                                                                        |
| 0.13.0         | **Chat Controls panel moved** into the model controls menu; top button opens a tabbed side panel. `ChatControls.svelte` deleted                                                                                  | Game Master, cast, video characters and per-chat instructions panels live in `Controls.svelte` / `ChatControls.svelte`; they need a new place in the tabbed panel                                                                                                                                                    |
| 0.13.1         | Integrations button folded into the + menu; memory and context now arrive as hidden tool results rather than in the system prompt (native mode)                                                                  | the fork's Memory toggle in `IntegrationsMenu.svelte` moves; anything assuming system-prompt placement needs re-checking                                                                                                                                                                                             |
| 0.13.4         | **Native video generation**                                                                                                                                                                                      | path, prefix and config-key collisions (section 3)                                                                                                                                                                                                                                                                   |
| 0.13.4         | Live update events renamed and multiplexed on the main `events` socket channel                                                                                                                                   | the fork's own `chat:message:incoming` event must be checked against the new envelope                                                                                                                                                                                                                                |
| 0.13.5         | **Each chat message stored separately; the upgrade converts the whole chat history**; pin/move/archive/share responses no longer carry the conversation                                                          | one-way data migration of every chat; fork code reading `chat.chat.history` from those responses breaks                                                                                                                                                                                                              |
| 0.13.5         | Pipelines moved under "Legacy" in admin settings                                                                                                                                                                 | the persistent-memory pipeline depends on a feature upstream now labels legacy                                                                                                                                                                                                                                       |
| 0.14.0         | Background generation API moved from `/api/v1/tasks` to `/api/v1/system_model`; `/api/v1/tasks` is now the project task board; `/api/tasks` replaced by `/api/v1/runs`                                           | the fork overlays `routers/tasks.py` and `utils/task.py`; copying them onto a 0.14 image would overwrite an unrelated router. `open_webui.tasks` import in incoming-messages breaks                                                                                                                                  |
| 0.14.0         | Tools and function hooks must be `async def` (auto-converted when possible)                                                                                                                                      | `filters/roleplay_context_condenser.py` and any workspace functions need checking                                                                                                                                                                                                                                    |
| 0.14.2         | **Browser sign-in uses HTTP-only cookies; no token in the response; everyone must sign in again.** Session binding needs Web Crypto and IndexedDB, which browsers only provide in secure contexts                | 677 `localStorage.token` reads in the fork's `src/`; the fork has iPhone-specific fixes and a commit titled "fix: stop video generation wedging outside secure contexts", which suggests it is reached over plain HTTP from other devices; if so, the new session binding needs testing on that path before cut-over |

### 5.3 Database migrations

- Alembic revisions: 34 at base, 91 on main (**57 new**). Fifteen releases are flagged "Database Migrations" (0.9.0, 0.9.3, 0.9.6, 0.10.0, 0.10.2, 0.11.0, 0.11.1, 0.12.0, 0.12.1, 0.13.0, 0.13.1, 0.13.5, 0.14.0, 0.14.1, 0.14.2). The legacy peewee migration directory (18 files) was removed.
- The 0.13.5 migration rewrites chat storage and is the big one. Upstream states downgrades are not supported, so the cut-over is one-way: a verified backup of the data volume (including `-wal`/`-shm`) is the only way back.
- First start on 0.13.4+ converts stored image settings into image connections, and `rag.web.*` / `task.*` / `terminal_server.*` config prefixes are renamed on startup. The fork's stored keys (`ui.replace_emdash_with_semicolon`, `video_generation.comfyui.*`) are not known to upstream and should survive, but `video_generation.enable` is now also upstream's key.
- The fork's seven tables are created outside Alembic and are not touched by upstream migrations.

### 5.4 Frontend toolchain

- No framework major bump: Svelte stays 5.x (`^5.0.0` -> `^5.59.2`), SvelteKit `^2.5.27`, Vite `^5.4.21`, Tailwind 4, TypeScript 5.5, vitest 1.6 are unchanged. Upstream components still use `export let` (only 4 of 965 files use runes), so the fork's Svelte 4-style components remain compatible.
- Dependency majors: `bits-ui` 0.21 -> 2.0 (menus, dropdowns, tooltips; touches every fork component using them), `marked` 9 -> 18 (the fork edits `TextToken.svelte`/`CodespanToken.svelte`), tiptap menus 2 -> 3, `uuid` 9 -> 11, `pyodide` 0.28 -> 314. Removed: `paneforge` (the old resizable Controls pane), `idb`. Added 16 (three.js/VRM avatars, noVNC, ruff-wasm, dagre, etc.).
- Build: upstream's `npm run build` now runs `node --max-old-space-size=12288` and a `crypto:verify` prebuild step, on `node:22-alpine` with `npm ci --force`. The fork builds on `node:20-slim` with `NODE_OPTIONS=--max-old-space-size=4096` and `npm install --legacy-peer-deps`. A 12 GB heap request needs Docker Desktop's WSL memory limit checked.
- The fork did not change `package.json`, so there is no dependency conflict to resolve, only the upgrade itself.
- `LICENSE` was reworded upstream (branding clause restructured; the 50-user exemption remains). Worth a read by the owner since the fork is public; no code impact.

## 6. How conflicts grow with distance

Simulated `git merge-tree` of the fork HEAD with each upstream release (`-X ignore-cr-at-eol`):

| Target                       | Upstream commits since base | Conflicted files | Conflict blocks | of which middleware.py |
| ---------------------------- | --------------------------- | ---------------- | --------------- | ---------------------- |
| 0.8.12 (what the image runs) | 244                         | 14               | 66              | 38                     |
| 0.9.0                        | 598                         | 21               | 84              | 37                     |
| 0.9.6                        | 1,043                       | 24               | 117             | 45                     |
| 0.10.2                       | 1,440                       | 30               | 143             | 45                     |
| 0.11.4                       | 2,956                       | 39               | 195             | 47                     |
| 0.12.5                       | 4,326                       | 40               | 223             | 46                     |
| 0.13.5                       | 5,525                       | 46               | 227             | 48                     |
| main (0.14.3)                | 6,705                       | 47               | 228             | 49                     |

At 0.8.12 only four frontend files conflict (`Chat.svelte`, `MessageInput.svelte`, `SearchModal.svelte`, `ChatMenu.svelte`); the rest are backend files, where much of the conflict is upstream's `ruff format` switch to single quotes (2026-03-24) meeting the fork's double-quoted copies, plus the 0.8.2-era `middleware.py`.

Stepping through intermediate releases buys nothing: the conflict count climbs steadily and each step would need its own working deployment and migration. Either stop at 0.8.12 or go straight to the current release.

## 7. Recommended strategy

**Do not rebase and do not merge to main.** Rebasing 149 commits replays the same hot files (`middleware.py` has 19 fork commits, `Chat.svelte`, `CallOverlay.svelte`) through thousands of upstream changes, and the earliest fork commits are whole-file drops from older upstream versions, so the first replayed commits conflict totally. A merge produces 228 blocks in which the "ours" side is frequently 0.8.2-0.8.10 upstream code rather than fork logic; resolving them is a rewrite done inside conflict markers, which is the hardest place to do one and the easiest to get subtly wrong.

Three stages, each independently valuable:

### Stage 0: stop the drift risk (small, verifiable by a build)

1. Pin the base image by digest: `FROM ghcr.io/open-webui/open-webui@sha256:b8095f79a6a8ffad8f830bdacc9b5b0aef805689b31bca0b065cc2424d3cfaeb` (the exact image in use now, so the rebuilt image is unchanged), and add a build-time assertion on the base's version (`/app/package.json` reads 0.8.12).
2. Add assertions to the six unasserted sed steps, or fold all the sed steps into one Python patch script in the style of the two existing ones (exact-count checks, loud failure).
3. Keep the anchor check from section 4 as a script that can be run against any candidate image or upstream ref.

### Stage 1: align the source with what actually runs, 0.8.12 (about 1-2 days)

- Merge upstream `9bd84258d` into the fork (14 conflicted files, 4 of them frontend).
- Rebuild `middleware.py`, `task.py`, `tasks.py`, `auths.py`, `images.py` as "0.8.12 file + fork delta" (the true middleware delta is +366/-8), drop the `tools.py` overlay and the `has_tool_server_access` stub, and decide whether `filter.py`/`models.py` edits should be deployed or deleted.
- Result: the overlay no longer reverts upstream fixes, repo and image agree on one version, `git diff <upstream ref>` finally shows the fork's real delta. Verifiable with the existing 13 backend and 6 frontend test files, `npm run build`, and the throwaway-instance recipe with a mock provider.
- This stage also makes Stage 2 cheaper, because it produces a clean, minimal statement of what the fork changes in each upstream file.

### Stage 2: port to the current release, area by area, on a fresh branch (about 20-30 working days)

Cut a branch from the upstream release commit and re-apply the fork as features, not as commits. Before porting, shrink the patch surface on the 0.8.12 line: move fork logic out of upstream files into fork-owned modules reached through a handful of one-line hook calls (the middleware delta is additive enough to allow this), and namespace the fork's video feature (`studio` or similar) so it stops colliding with upstream's.

| Area                       | Work                                                                                                                                                                                                                                | Rough effort                                           |
| -------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------ |
| Deploy and registration    | version-pinned base; config through `DEFAULT_CONFIG`/`Config.get` instead of `PersistentConfig` and `app.state.config`; router registration; scheduler start in `lifespan`; Python 3.12                                             | 1-2 days                                               |
| Fork-owned backend modules | ~23 `await` conversions, 5 config reads, `open_webui.tasks` -> runs, rename video router/package, adapt to per-message chat storage and end-of-stream persistence                                                                   | 2-3 days                                               |
| `middleware.py` hooks      | character personality, chat instructions, narrate-my-turn, Game Master brief, image status, em-dash replacement, `filter_ids` re-injection, chat video handler, re-applied to a 7,303-line file with native tool calling as default | 3-5 days, highest risk                                 |
| Images                     | reconcile model selector / regenerate / prompt metadata with upstream image connections; drop what upstream now provides                                                                                                            | 1-3 days                                               |
| Video Studio               | coexist with or build on upstream's ComfyUI video connections; keep the queue, characters, scene cast                                                                                                                               | 2-3 days                                               |
| Voice                      | re-apply adaptive threshold, mute, hallucination filter, push-to-talk and iOS fixes to the new CallOverlay and audio package                                                                                                        | 2-4 days, needs a real phone                           |
| Chat UI                    | `Chat.svelte` (2.5x larger upstream), `MessageInput`, `ResponseMessage`, `Messages`, `Sidebar`, Integrations in the + menu, new home for the Controls-panel features, `bits-ui` 2                                                   | 4-6 days                                               |
| Settings                   | Interface settings (file deleted upstream), admin General/Images                                                                                                                                                                    | 1-2 days                                               |
| Fork pages                 | `/video`, `/characters`, `/memories`, `/workspace/jobs`; cookie auth instead of `localStorage.token`; workspace layout is now 5 lines                                                                                               | 1-2 days                                               |
| Scheduled jobs             | keep, or retire in favour of upstream Automations (scheduled runs, Python actions, run history)                                                                                                                                     | 0.5-1 day to keep                                      |
| Pipelines and memory       | async-correct filter-toggle patch with a test that proves an untoggled pipeline is skipped; confirm the legacy Pipelines path still calls inlet/outlet                                                                              | 0.5-1 day                                              |
| Data migration rehearsal   | run all 57 migrations against a **copy** of the data volume in a throwaway container; check chats, fork tables, config keys, image-connection conversion                                                                            | 1 day, needs the owner's go-ahead to copy the database |
| Cut-over                   | backup, deploy, sign in again, acceptance pass                                                                                                                                                                                      | 0.5 day, attended                                      |

Upstream features that let the fork shrink: empty-recording handling (retire the audio patch), several image models with per-request model selection, Automations (scheduled jobs), per-model follow-up/title/tag switches, follow-up improvements, personal and folder memories (not a replacement for the persistent-memory pipeline, but worth knowing).

## 8. What can be automated

- **Anchor and overlay checks**: count each anchor in a candidate image; assert image version equals repo base version; list overlaid files whose upstream ancestor differs from the image's copy. These would have caught every issue in section 2.
- **Conflict census**: the `merge-tree` simulation into a scratch object directory is side-effect free and takes seconds; run it on a schedule against a fresh fetch to track drift.
- **Mechanical codemods**: run upstream's `ruff format` settings (line length 120, single quotes) over the fork's backend files before any merge to remove quote-only conflicts; rewrite `localStorage.token` call sites to upstream's accessor; insert `await` at the 23 model call sites with a test or lint that fails on an un-awaited coroutine (`-W error::RuntimeWarning` in pytest catches "coroutine was never awaited").
- **Regression net**: the fork's 13 backend and 6 frontend test files, `npm run build`, `svelte-check`, and the throwaway-instance recipe with a mock provider (now `scripts/dev_instance.sh`) verify wiring per area without the live service.
- **Migration rehearsal**: fully scriptable against a copy of the volume.
- **Not automatable**: voice on a physical iPhone, the feel of roleplay and Game Master prompts after middleware changes, video output quality, and the cut-over itself (one-way migration, forced re-login). These need the owner.

## 9. Risks

1. **One-way database migration** of all chat history (0.13.5). A failed or half-verified cut-over can only be undone from a full backup of the volume.
2. **Silent behaviour changes instead of errors**: un-awaited coroutines are truthy; the pipeline filter-toggle patch applies cleanly on main and then does nothing; Dockerfile assertions for video registration pass falsely against upstream's own video lines. Tests must assert behaviour, not presence.
3. **Memory recording**: the opt-in guarantee rests on the filter-toggle path, which is exactly where the silent failure above lands, and on Pipelines, which upstream now files under Legacy. The pipelines container also holds hand-installed state in its writable layer.
4. **Prompt-assembly drift**: native tool calling by default and context delivered as hidden tool results change where the fork's persona, instructions and Game Master briefs sit relative to everything else. Wiring can be tested; quality cannot.
5. **Voice**: the most heavily rewritten file on both sides (26 conflict blocks), with iOS-specific fixes that only a device can confirm.
6. **Sign-in over plain HTTP**: 0.14.2 session binding needs secure-context browser APIs; phone access over LAN HTTP may need HTTPS or a setting change.
7. **Name collisions with upstream video** (router path, API prefix, config key, API client, icon) leading to the wrong feature being enabled or the wrong router registered.
8. **Floating base tag** (today): any pull breaks the build until Stage 0 is done. Since then: Stage 0 is done and the base is pinned.
9. **Withheld security fixes**: releases since 0.12.4 do not list their security fixes, so the exposure from staying on 0.8.12 cannot be itemised and grows with each release.
10. **Moving target**: upstream has averaged about 720 commits a month since the fork's base and landed about 1,460 in the month before 0.14.3. A port that takes six weeks is 1,000-2,000 commits stale on arrival unless the hook-module refactor makes follow-up syncs cheap.
11. **Build resources**: upstream's frontend build asks for a 12 GB Node heap.
12. **Estimate uncertainty**: the 20-30 day figure assumes Stage 1 is done first and the patch surface is reduced before porting. Without that, add half again. The middleware and chat-UI rows are the least certain.

## 10. Reference data

- Upstream ref: `refs/upstream/main` = `8f8ff29b4c6e869049ccc915b2d73ab5ff3f03d4` (2026-12-18). Remove with `git update-ref -d refs/upstream/main` if it is not wanted.
- Release commits (first-parent on upstream main): 0.8.11 `4d058a125`, 0.8.12 `9bd84258d`, 0.9.0 `f31768e20`, 0.9.6 `b3e9d16b6`, 0.10.0 `4d2e13cf2`, 0.10.2 `ecd48e2f7`, 0.11.0 `f9590b801`, 0.11.4 `8bd8b4fac`, 0.12.0 `15818d88f`, 0.12.5 `f7ac7ee10`, 0.13.0 `c38885a1a`, 0.13.5 `926f826ea`, 0.14.0 `f8e9e6cef`, 0.14.3 `dd63cdd5e`.
- Fork size: 135 files changed vs base, +23,718 / -1,721 (whitespace-insensitive); 53 upstream files modified, 82 files added.
- The working lists behind these figures (the upstream changelog from 0.8.11 to 0.14.3, the 47 conflicted paths, the release commits and the per-file change counts) were not kept. They can be regenerated from the refs above: `git show refs/upstream/main:CHANGELOG.md`, `git merge-tree`, and `git diff --numstat e4e69a10e refs/upstream/main`.
