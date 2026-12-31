# Video Studio

Video Studio is the fork's dedicated video mode, backed by a MiniMax-H3 workflow in a ComfyUI that runs on the host. Video generation from a normal chat stays text-only. This document covers what the user sees, the API, what the code assumes about the ComfyUI graph, and where the code lives.

Related documents: [comfyui-host.md](comfyui-host.md) (how ComfyUI is kept running), [deployment.md](deployment.md) (the timeout setting and why a redeploy drops jobs), [known-limitations.md](known-limitations.md) (open items), and [changes-2026-12-25.md](changes-2026-12-25.md) (where the logic moved during the review of that day).

When working on this page, do not open, render, download or inspect stored media. Change the code, try it on the throwaway instance, and let the owner check the result.

## User-visible behavior

### Regular chat

The existing chat video control is intentionally **Text-to-Video only**. It supports 3, 5, and 10 second clips. Images in a normal chat are not passed to the selected chat model for video generation.

### Video Studio

The sidebar has a separate Video Studio mode at `src/routes/(app)/video/+page.svelte`. It deliberately omits ordinary chat bells and whistles, but reuses the model selector and existing OpenAI-compatible chat completion helper for prompt drafting.

Flow:

1. Choose a chat model and workflow mode: Text, Image (first frame), First + last frame, or Reference.
2. Upload PNG/JPEG/WebP images (maximum 25 MB each). Images are kept in the browser as data URLs and sent only to the video endpoint; the prompt model receives metadata only (name, MIME type, dimensions, size, and role).
3. Ask the selected chat model to draft an H3 prompt, edit/review the draft, and explicitly approve it.
4. Choose aspect ratio (16:9, 9:16, 1:1), quality (0.2, 0.4 or 0.8 MP), duration (3, 5, 10, or 15 seconds), and seed. A filming style (`src/lib/utils/videoStyles.ts`) can also be chosen; it is direction for the drafting model and only reaches the video through the drafted prompt.
5. Submit to ComfyUI. Progress/status and errors remain visible during the generation, which takes minutes (see the measured figures under [LoRA toggles](#lora-toggles-and-how-to-roll-back)).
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

The live container therefore pins `COMFYUI_VIDEO_TIMEOUT=2400`. `docker-compose.yaml` sets it explicitly rather than relying on an inherited environment. It was not persisted in the config DB when this was written (`video_generation` was `{}`), so the environment value wins; if someone ever sets it through the admin UI, the stored value takes precedence and the env var stops having an effect.

**Known gap:** a timed-out job is abandoned rather than recoverable. Since 2026-12-25 the job records its ComfyUI `prompt_id`, logs it ("Video job X is ComfyUI prompt Y") and names it in the timeout error, so the finished file can be found by hand. Nothing re-attaches to a prompt after the wait ends or after a restart, and ComfyUI's own `/history` is in-memory and lost when it restarts.

### LoRA toggles and how to roll back

The studio's generation settings have four LoRA controls: a **Turbo** checkbox, which is **on by default**, and three choices that are off by default: a **motion** LoRA (off, or one of the interchangeable ones in `MOTION_LORAS`), a **style** LoRA (off, or one of `STYLE_LORAS`) and a **detail** LoRA (off, or one of `DETAIL_LORAS`). The tables are in `backend/open_webui/utils/videos/comfyui.py`. The design began as two independent checkboxes, turbo and the `hmmotion` motion LoRA, and the description below was written for those two; the style and detail slots were added later on the same pattern, each in its own slot so they combine with the others.

Each LoRA that is switched on adds a model-only LoRA between the UNet and the nodes consuming it, followed by a sigma shift:

```text
UNet -> [hmmotion 1.0] -> [turbo 0.5] -> MiniMaxH3SigmaShift(video 6, audio 3)
     -> BasicGuider + BasicScheduler
```

Any LoRA on gives `euler` at 12 steps, unless the request asks for 8 (see Steps below). **Those sampler settings are identical
for every combination on purpose**: toggling one LoRA then changes only which
weights load, so an A/B isolates the LoRA rather than confounding it with a step
count change. The figures come from the hmmotion recommendation; turbo is an
8-step distillation being run at 12, which is safe but more steps than its design
point. A test asserts the settings match across all three on-combinations of motion and turbo.

**Steps** is the one sampler setting the studio lets a request change: 12 (what every clip
before 2026-12-30 used) or 8, the turbo LoRA's design point. In the studio the choice follows
the Turbo LoRA tick box: ticking it picks 8 and unticking it picks 12, and since turbo starts
ticked the page opens on 8. Only the tick box moves it, so a choice made in Steps afterwards
stays until turbo is next toggled. The server's own default, used when a request leaves `steps`
out (a video asked for in a regular chat does), is still 12. It is the `steps`
form field, `MOTION_STEP_CHOICES` in `comfyui.py`, and it is recorded in the clip's
metadata beside the LoRA settings. Like them, it is not changed by loading an earlier clip's
settings. With every LoRA off it has no effect: that graph keeps
its own 20 steps. Measured on the host's card with one made-up 10-second 16:9 clip at 0.4 MP,
turbo on, same seed: 270 s at 12 steps and 190 s at 8. Stills from the two looked equally clean,
faces and hands included; motion and sound were not judged. The same clip at 8 steps with turbo
at strength 1.0 instead of 0.5 took the same 190 s and looked slightly crisper in stills; turbo's
strength is not a setting yet.

Later tests the same day found that 8 steps is less dependable in reference mode. With one
reference picture (a frame taken from a rendered clip) and one voice, a garden clip came out
smeared or covered in a mesh pattern four times out of four (0.2 MP with three seeds, at turbo
strength 0.5 and 1.0, and 0.4 MP with one), where 12 steps on the same seed was clean. The
owner's own run the same evening, with four pictures of two subjects plus a voice at 0.2 MP,
8 steps and sparse attention, was clean and took 91 s. So it depends on the references or the
subject, not on reference mode as such; the studio shows a hint beside Steps saying that 12
steps is the fix when a reference clip comes out that way. In text mode
one seed of three gave a mesh-patterned hedge at 0.2 MP and the other two were clean, so there
a new seed is the fix. ComfyUI 0.31.0 and 0.50.0 gave the same pictures for the same workflow
and seed, so none of this came from the update.

**Sparse attention** is a tick box under Steps. Since 2026-12-31 it is ticked when the page
opens, after the owner's renders with it came out well; unticking it lasts for the visit. The
server's own default is still off, so a video asked for in a regular chat renders without it.
It is the `sparse_attention` form field and `apply_sparse_attention` in `comfyui.py`,
which puts ComfyUI's core `BlockSparseAttention` node ("Model Sparse Attention", experimental)
last in the model chain, after any LoRA and the sigma shift, so it works with every LoRA on or
off. The method is `spark-attn` keeping 20% of key blocks, the node's default, which needs no
specially trained weights; everything else is the node's default too, including
`sink_conditioning`, which keeps the text, voice and reference rows exact. Under the node's
`min_tokens` (12,288) attention stays dense, so a short clip at 0.2 MP renders exactly as
without it; a 10-second 0.4 MP clip is about 30,000 tokens. **It needs ComfyUI 0.50.0 or
later**: an older ComfyUI rejects the workflow, and the studio shows that as the job's error.
Measured on the host's card (ComfyUI 0.50.0, 10 seconds, 0.4 MP, turbo on, warm): text mode at
8 steps 179 s without and 111 s with; text mode at 12 steps 152 s with; reference mode at 12
steps 282 s without and 176 s with. The picture from a given seed changes, as it does with any
change to the model. Stills looked as clean with it as without; motion and sound are for the
owner to judge. The node's other training-free method, `sol-attn`, took the same time and in
the one clip tried left more clutter and a duplicated object, so it is not offered.

Absent LoRAs are skipped rather than bypassed, so turbo-only chains straight from
the UNet with no hmmotion node present. LoRA files live in
`C:\AI\ComfyUI-H3\models\loras\`. Node ids differ between the text and reference
graphs (`105:6/105:16/105:9/105:17` versus `127/126/124/123`), which is why
`apply_motion_loras` takes them as arguments.

**Rolling back is switching every LoRA off**, which restores a graph byte-identical to
the original 20-step `res_multistep` path; a test asserts no LoRA or shift node
appears when motion and turbo are both off. Deeper fallbacks: image `open-webui-voice-plus:pre-lora`, commit tag
`known-good-minimax-20s` (`0c3b95302`). Measured: ~4 min per 10s clip at 20 steps,
~3 min with both LoRAs, audio and video both intact.

### Ideas not taken up yet

A public write-up by an H3 user (about 1,750 clips on a 16 GB card, December 2026) prompted the 0.8 MP level and the drafting rules. What it also used, and what each would need here:

- **New H3 nodes in ComfyUI 0.50.0.** The update that brought sparse attention also added `MiniMaxH3LatentUpscaleWithModel`, `MiniMaxH3ContextWindows`, `MiniMaxH3AddGuide`, `MiniMaxH3ImageConditioning` and `MiniMaxH3FunControlNetApply`. None is used or has been tried here.
- **Frame interpolation.** `FrameInterpolationModelLoader` and `FrameInterpolate` are core nodes and present on the host, but `models/frame_interpolation/` is empty. The documented model is `film_net_fp16.safetensors` from the `Comfy-Org/frame_interpolation` repository. The graph would decode, interpolate, and create the video at the multiplied frame rate.
- **Upscaling.** `UpscaleModelLoader` and `ImageUpscaleWithModel` are present; `models/upscale_models/` is empty. The write-up's face-aware upscaler is its author's own tool and is not available.
- **Other checkpoints.** The write-up uses a community fine-tune in place of the stock int8 model. The graph builder names the stock files; nothing else has been tried.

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
- `src/lib/utils/videoStudio/` — the page's pure logic, with tests: queue following, clip mode, job ids, sent briefs, prompt-model persistence, reference sheet.
- `src/lib/utils/sceneCast.ts`, `src/lib/utils/videoStyles.ts`, `src/lib/utils/voiceCasting.ts` — scene cast, filming styles and voice casting helpers, each with a test file beside it.
- `src/lib/components/layout/Sidebar.svelte` — sidebar navigation entry.
- `src/lib/apis/videos/index.ts` — typed frontend calls for generation and history.
- `backend/open_webui/routers/videos.py` — authenticated generation, job, character and history routes, request validation, file storage and metadata.
- `backend/open_webui/models/video_characters.py` — the character library and its per-chat attachments.
- `backend/open_webui/utils/videos/comfyui.py` — MiniMax-H3 workflow construction, image upload, queueing, polling and MP4 download.
- `backend/open_webui/utils/videos/portrait.py`, `backend/open_webui/utils/videos/scene_cast.py` — portrait jobs on the same queue, and working out who is in a scene.
- `backend/open_webui/test/utils/test_videos_comfyui.py` — focused ComfyUI workflow tests. Also `test_comfyui_client.py`, `test_video_queue.py`, `test_video_router_helpers.py`, `test_video_scene_cast.py`, `test_video_characters_model.py` and `test_video_characters_routes.py` in the same folder.
- `Dockerfile` — builds from the upstream Open WebUI image and applies the local patches. Treat its patching/assertion logic as authoritative; do not edit the generated image directly. How that works is in [deployment.md](deployment.md#how-the-image-is-assembled).

## API contract

The router is registered under `/api/v1/videos`. Its routes, from `backend/open_webui/routers/videos.py`:

| Method and path                                                                                                                                                                                                         | Purpose                                                                        |
| ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------ |
| `POST /generations`                                                                                                                                                                                                     | Generate one clip and wait for it.                                             |
| `GET /generations/jobs`                                                                                                                                                                                                 | The caller's jobs that are still waiting or running, in queue order.           |
| `POST /generations/jobs`                                                                                                                                                                                                | Queue a generation as a background job.                                        |
| `GET /generations/jobs/{job_id}`                                                                                                                                                                                        | Status of one job.                                                             |
| `DELETE /generations/jobs/{job_id}`                                                                                                                                                                                     | Cancel a waiting job; with `?interrupt=true`, also stop one that is rendering (the queue's Stop button). The job answers `running` with `stopping: true` and turns `cancelled` when ComfyUI lets go; one still uploading its pictures is stopped as soon as it has a prompt. |
| `GET /history`                                                                                                                                                                                                          | Previously generated videos.                                                   |
| `GET /characters`, `POST /characters`, `POST /characters/{character_id}`, `DELETE /characters/{character_id}`                                                                                                           | The character library.                                                         |
| `GET /characters/chat/{chat_id}`, `POST` and `DELETE /characters/chat/{chat_id}/attach/{character_id}`, `POST /characters/chat/{chat_id}/state/{character_id}`, `POST /characters/chat/{chat_id}/outfit/{character_id}` | The characters attached to a chat, and their per-chat state.                   |

Generation:

```text
POST /api/v1/videos/generations
```

Form fields include `prompt`, `mode` (`text` or `reference`), `aspect_ratio`, `megapixels` (`0.2`, `0.4` or `0.8`), `duration` (`3`, `5`, `10`, or `15`), `steps` (`8` or `12`), `sparse_attention`, `seed`, optional `first_frame_data_url`, optional `last_frame_data_url`, ordered `reference_image_data_urls` (or ordered `reference_images`, each `{file_id}` for a picture already on the server or `{data_url}` for a fresh one, which the studio uses so library pictures are not re-uploaded), voice references as `reference_audio_data_urls` or `reference_audio_file_ids`, and optional chat/message IDs. First-frame and first/last-frame workflows use `mode=text` and are inferred from the supplied frame fields. The LoRA fields are `turbo_lora`, `motion_lora`, `motion_lora_variant`, `style_lora` and `detail_lora`; `style` and `pov_subject` record the filming style the brief was drafted with.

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

`limit` is 1–100. An optional `chat_id` keeps only the videos generated for that chat. Results come from the caller's own file rows (`_iter_user_file_rows(user.id)`, which reads four columns, newest first), so history is strictly user-scoped even for admins. The backend filters video files whose nested `meta.data` contains a generation prompt, returns newest first, and includes file ID/URL/name/type plus prompt, mode, aspect, megapixels, duration, seed, frame flags, and `created_at`.

Video Studio exposes permanent deletion on each history card behind a confirmation dialog. It deliberately uses OWUI's existing authenticated file endpoint, which enforces owner/admin/write access and removes both the file record and stored MP4.

The seed is returned as a string. JavaScript-safe random seeds are generated in `[0, 2**53 - 1]`; this avoids regeneration failures caused by unsafe or malformed values. Omitting `seed` entirely makes the backend pick a fresh random one.

Svelte’s `bind:value` on `<input type="number">` sets the bound variable to `null`, not `''`, when the field is cleared. The Video Studio seed check must treat `null`/`undefined` and `''` alike as “no seed”; a bare `String(seed).trim()` turns `null` into the literal `"null"` and produces a spurious “Seed must be a non-negative whole number” error instead of a new random seed. The seed box is auto-repopulated with the seed that was used after each generation, so clearing it is the deliberate way to get a new one.

## ComfyUI assumptions

The host's ComfyUI is version 0.50.0, updated from 0.31.0 on 2026-12-30 by fast-forwarding its checkout to the `v0.50.0` tag and running `pip install -r requirements.txt`; PyTorch was not changed. The same text, reference and portrait workflows were run on both versions and gave the same pictures for the same seed. The package list from before the update is `C:\AI\ComfyUI-H3\rollback-0.31.0-pip-freeze.txt`; going back is `git checkout 2a68ce3` there, reinstalling `comfy-kitchen==0.2.28` and `comfy-aimdo==0.4.13`, and restarting ComfyUI. The sparse attention option needs 0.50.0.

Every request the client makes goes under `/api` (`ComfyUIVideoClient.api_url`), because 0.50.0 logs the same routes without the prefix as deprecated and due for removal. 0.31.0 answers both forms too. The stand-in ComfyUI of the throwaway instance answers only under `/api`, so a request that loses the prefix fails there first.

The installed tested models are:

```text
minimax_h3_fl2va_pruned_int8_convrot.safetensors
minimax_h3_ref2va_pruned_int8_convrot.safetensors
qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors
minimax_h3_video_vae_fp16.safetensors
minimax_h3_audio_vae_fp32.safetensors
```

The workflow uses the tested FL2VA graph, including node `105:104` (`MiniMaxH3ImageToVideo`) and optional `LoadImage` nodes `114` (first frame) and `115` (last frame). Uploaded pictures and voices are named by content, `owui-video-<32 hex of the SHA-256><ext>`, via ComfyUI `/upload/image` with `overwrite=false`: ComfyUI keeps the existing file when the bytes match, so two renders that overlap share one file.

**Uploads are deleted after the render.** ComfyUI has no request that deletes an input file, so `docker-compose.yaml` mounts the host's `C:/AI/ComfyUI-H3/input` at `/app/comfyui_input` and names it in `COMFYUI_VIDEO_INPUT_DIR`. `InputUploads` in `utils/videos/uploads.py` holds the names a render uploaded and deletes them when `ComfyUIVideoClient.generate` returns or raises: finished, failed, timed out or stopped. A name held by another render in the same process is left for that render to delete. Each clean-up also removes leftovers, the app's own files older than an hour that no render holds, which is what a restart in the middle of a render leaves behind. Only files named `owui-video-<32 hex>…` directly in that folder are ever deleted (the form used before 2026-12-25, `owui-video-<32 hex>-<filename>`, included); links and subfolders are skipped and anything else in the folder is untouched. With the variable unset or the folder missing, as on the throwaway instance, nothing is deleted. A failed delete is logged and never fails the render.

Reference mode uses the official `MiniMaxH3ReferenceToVideo` graph and dedicated Ref2VA diffusion model. Ordered `LoadImage` nodes are wired into `ref_images.ref_image_0` through `ref_images.ref_image_8`; `ref_image_size` is `match`.

The resolution map is approximately:

```text
16:9: 0.2 MP = 608x352, 0.4 MP = 864x480, 0.8 MP = 1184x672
9:16: 0.2 MP = 352x608, 0.4 MP = 480x864, 0.8 MP = 672x1184
1:1:  0.2 MP = 448x448, 0.4 MP = 640x640, 0.8 MP = 896x896
```

**0.8 MP is the high-quality level, added 2026-12-30; 0.2 and 0.4 MP are unchanged and 0.2 is still the default.** One measurement on the host's 16 GB card: a 10-second 16:9 text clip with turbo on (12 steps) took 12m49s at 0.8 MP, against about 2m40s at 0.4 MP, and the least free VRAM seen was 7 GB. Longer clips, reference mode and the 20-step path have not been timed at 0.8 MP. Because a render that outlives its timeout is lost to the studio, `_render_timeout` in `routers/videos.py` allows a 0.8 MP render three times `COMFYUI_VIDEO_TIMEOUT` (two hours on the live service). The model's own default size is 1344x768, a little above this level.

Frame count is derived from duration at 24 fps and rounded to the workflow’s required 17-frame cadence. Do not change model/node names without checking the installed ComfyUI workflow and the focused tests.

Production T2V/I2V prompts use contiguous `[Xs-Ys]` segments covering the exact duration, with 2-3 segments around 5 seconds, 4-5 around 10 seconds and 6-7 around 15 seconds. Ref2VA prompts use the six-section template `subject_definitions`, `summary`, `retention_analysis`, `detailed_description`, `overall_soundscape`, and `non_diegetic_music`. Keep Picture labels stable and in upload order.

**Detailed drafting** is a tick box under the creative direction, off by default and remembered in the user's settings (`videoPromptDetailedDrafting`). It applies at every resolution. With it off, the drafting request is exactly the one sent before the option existed. With it on, both drafting prompts end with `SCENE_CRAFT_RULES` from `src/lib/utils/videoStudio/sceneCraft.ts`: settle one coherent world for the clip (above all a reason for the camera to be there) without changing what happens; describe a specific place, since a thin scene makes the model copy its reference picture; leave no runtime empty, because unscripted time renders as slow, floating motion and asking for "real time" does not prevent it; script or silence every background voice; and keep readable text to large, short captions. With it on, the constraints also give a limit on separate spoken lines, one for each five seconds (`dialogueLineBudget`), because the model speaks every line it is given and rushes them rather than dropping one. A draft over that limit gets a warning, as one over the spoken-word budget does. These rules came from a public write-up by an H3 user who compared prompts on fixed seeds over about 1,750 clips; they have not been A/B tested here.

While the brief on screen has more spoken words than fit the clip, the warning under it carries a **Reduce the dialogue** button. It runs the same revision as Suggest changes with the fixed note "Reduce the dialogue without changing the meaning." (`REDUCE_DIALOGUE_NOTES` in the page), leaves anything typed in the notes box alone, and can be undone with Undo last changes. The warning and the button stay until the count is inside the budget, so it can be pressed again.
