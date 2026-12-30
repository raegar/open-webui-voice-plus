# Known limitations and next work

Open items, gathered in one place. The first section is the Video Studio list kept since the studio was built. The second collects what the review of 2026-12-25 looked at and left open; [changes-2026-12-25.md](changes-2026-12-25.md) describes each area and is where those sentences come from. The last sections are about the repository itself and about upstream.

## Video Studio

- Reference mode takes pictures and voice references. The underlying node also supports reference video and reference-video audio (`ref_videos`, `ref_video_audios`), but those upload and loader paths are not exposed in Video Studio yet.
- Active job status survives browser suspension but not an OWUI container restart; completed MP4s remain persistent. A durable database/Redis job table would remove this limitation.
- A job that times out is abandoned rather than recovered. Its ComfyUI `prompt_id` is logged and named in the error so the file can be found by hand; see [video-studio.md](video-studio.md#generation-timeout).
- Uploaded source frames are used by the workflow but are not persisted as OWUI files for later re-editing.
- Prompt drafting intentionally sends image metadata, never image bytes, to the selected chat model.
- The router has tests that call its functions directly (`test_video_queue.py`, `test_video_router_helpers.py`, `test_video_characters_routes.py`). There is still no test that signs in and reads `/api/v1/videos/history` over HTTP. Add one if changing metadata or access control.
- Keep regular chat on the text-only pipeline unless the product requirement explicitly changes.
- Do not open, render, download or inspect stored media when working on the video page. Change the code, try it on the throwaway instance, and let the owner verify visually.
- The generation response carries the file's `id`, but the studio still removes the current video from the refreshed history by `url`. Switch that comparison to `id` if a sturdier key is ever needed.
- Only Video Studio's uploads (`owui-video-*`) are deleted from ComfyUI's input folder. Anything another tool or workflow puts there stays.
- Continuation captures the final frame in the browser and re-uploads it as a PNG data URL, so each link in a chain is re-encoded. A backend ffmpeg extraction would avoid the round trip and the generation loss if chains get long.
- Continuation chains are not recorded anywhere. Nothing in the stored metadata links a clip to the one it continues from, so a multi-clip sequence cannot be reassembled after a reload. Add a `continued_from` file ID to the generation metadata if stitching or sequence views are ever wanted.
- `ref_image_size` is fixed at `match`; see [video-studio.md](video-studio.md#not-yet-exposed-ref_image_size).
- ComfyUI 0.50.0 logs a deprecation warning for every request made without the `/api` prefix and says those routes will be removed. Video Studio's client (`/prompt`, `/queue`, `/history`, `/view`, `/upload/image`, `/interrupt`, `/free`), the stand-in ComfyUI in `scripts/dev/mock_comfyui.py` and the host's `watchdog_guard.ps1` (`/system_stats`, `/queue`, `/history`, `/free`) all use the unprefixed routes. They still work. Before a ComfyUI update that removes them, move all three to `/api/...`, which 0.31.0 and 0.50.0 both answer; a watchdog left on the old routes would take a healthy ComfyUI for a hung one and restart it.
- 8 steps is unreliable with reference pictures; the studio warns but does not prevent it. See [video-studio.md](video-studio.md) under Steps.

## Left open by the review of 2026-12-25

- **Work mode and private chats.** The first load fails open if `GET /privacy/chats` fails.
- **Voice mode.** Not tried with a microphone: mute mid-utterance on iPhone Safari. A recorder can be orphaned after a manual send. An interrupt while the next sentence is being fetched does not cancel the queue.
- **Video backend.** A cancel request recorded before a real failure shows the job as cancelled. The start-up migration deletes chat links to entries of kind outfit, so a profile switched to Outfit by mistake loses its place at the next restart. ComfyUI keeps its own copy of every render and reference, which Open WebUI cannot delete.
- **Game Master backend.** A reply stopped half-way cannot be told from a finished one, so its NPC counts as arrived. An uploaded portrait stops being shown if the GM renames the NPC and rewords their look in the same plan. [game-master-design.md](game-master-design.md) does not yet describe what changed on 2026-12-25.
- **Game Master panels.** An NPC renamed and reworded in one plan shows "No portrait" in the Cast until redrawn or uploaded again, though the server still counts the old upload.
- **Image router.** A cold start with a picked model can still time out at 180 s while Forge finishes the image.
- **Memories page.** A full "Re-link characters" no longer corrects a wrong first link of a text that appears in two chats; that was the accepted cost of keeping recorded links stable.
- **Scheduled jobs page.** A job whose model no longer exists shows nothing selected in the model picker and can be saved unchanged.
- **Chat page.** Regenerate is still offered on incoming messages (hiding it needs the keyboard shortcut in `(app)/+layout.svelte` handled). `Navbar.svelte` and `initNewChat` still call `replaceState` with the wrong state.

## The repository

- Upstream's helper scripts and compose variants are still in the tree (`run.sh`, `Makefile`, `run-compose.sh`, `confirm_remove.sh`, `run-ollama-docker.sh`, `update_ollama_models.sh`, `docker-compose.*.yaml`). They do not describe this deployment, and some would recreate the live container without its environment. Removing them is a decision for the owner.
- Upstream's publishing workflows are still under `.github/workflows/` (`docker-build.yaml`, `release-pypi.yml`, `build-release.yml`, `format-backend.yaml`, `format-build-frontend.yaml`), with `.github/dependabot.yml`. They are written for upstream's repository, not this fork.
- The checkout carries fork edits to `utils/filter.py` and `utils/models.py` that the image does not install, and a `routers/pipelines.py` that is only a record of what the patch script produces. `sh scripts/check_assembly.sh` lists them on every run.
- `.claude/settings.json` still names two folders on the abandoned `D:` drive. It is a permission file, so changing it is left to the owner.
- Only two of the host's ComfyUI scripts are versioned in `scripts/comfyui/`; see [comfyui-host.md](comfyui-host.md).
- There is no commit hook that scans for secrets or private names. The scan before each commit is a habit, described in [`CLAUDE.md`](../CLAUDE.md).

## Upstream

The fork's source is Open WebUI 0.8.10 and its image is 0.8.12, while upstream is at 0.14.x. Catching up is a port, not a merge. The assessment and a staged plan are in [upstream-sync.md](upstream-sync.md).
