# CLAUDE.md

Notes for an agent starting a session in this repository. This file is short on purpose; the detail is in [`docs/`](docs/README.md).

## What this is

A personal, single-user fork of [Open WebUI](https://github.com/open-webui/open-webui), kept in a **public** GitHub repository. It adds Video Studio (a local ComfyUI workflow), a character library, a Game Master, a Memories browser, work mode, scheduled jobs, incoming messages and changes to voice mode.

It runs as one Docker container, `open-webui`, from the image `open-webui-voice-plus:latest`, described by `docker-compose.yaml`. All user data is in the external named volume `open-webui` (SQLite). ComfyUI runs on the host, not in a container. Development continues in this repository; keep that Docker-based deployment shape.

## The deployment model

The image starts from upstream's Open WebUI 0.8.12 image, pinned by digest in the `Dockerfile`, and replaces its frontend with one built from this repository's `src/`, so the whole frontend is live. `scripts/overlay_backend.py` then installs every file under `backend/open_webui/utils/`, `models/` and `routers/` that upstream does not have, plus the six upstream files in its `REPLACED` list, and `scripts/patch_upstream.py` makes asserted edits to upstream's `main.py`, `config.py`, `routers/pipelines.py` and `routers/audio.py`. An edit in this checkout to any other upstream backend file is not live, and `scripts/check_image.py` fails the build if the assembled backend is incomplete.

What follows from that:

- A new fork module under `utils/`, `models/` or `routers/` ships with no other change. A new router also needs one line in `ROUTERS` in `scripts/patch_upstream.py`.
- To change one of the four patched files, change the patch script (or the single-file script it runs), then run `sh scripts/check_assembly.sh --write-expected`.
- The source tree is upstream 0.8.10 (`e4e69a10e`) plus the fork, but the backend that runs is 0.8.12 (`9bd84258d`). For a backend file the image keeps, read `git show 9bd84258d:backend/open_webui/<path>`, not the checkout. In a fresh clone, fetch that commit first; `scripts/check_assembly.sh` prints the command.
- The fork's change to an upstream file is `git diff -w e4e69a10e -- <path>`.
- The replaced files descend from older upstream versions than the image, so they do not contain every 0.8.12 fix. See [docs/upstream-sync.md](docs/upstream-sync.md).

## How to test

Run from the repository root in Git Bash.

```sh
sh scripts/verify.sh                                  # everything: assembly check, frontend tests, backend tests
sh scripts/test_backend.sh test_video_queue.py -k cancel   # backend tests; arguments go to pytest
npx vitest run src/lib/utils/workMode.test.ts         # frontend unit tests (no argument: all of them)
node scripts/dev/compile_svelte.mjs "src/routes/(app)/video/+page.svelte"   # does one Svelte file compile
sh scripts/dev_instance.sh start                      # throwaway app on 127.0.0.1:3111, fake provider, empty database
sh scripts/dev_instance.sh requests                   # what the fake provider was sent
sh scripts/dev_instance.sh stop
```

Backend tests run in a throwaway container made from the built image, with this checkout's fork files installed over it; the repository's `.venv` cannot run them. `npm run check` reports many diagnostics that predate the fork's work, so it is not a gate. More in [docs/testing.md](docs/testing.md).

## How to deploy

```sh
sh scripts/deploy.sh --dry-run    # prints the plan, changes nothing
sh scripts/deploy.sh
```

The script builds a candidate image, runs `scripts/verify.sh --image` on it, waits for the video queue to empty, deploys with `docker compose up -d`, and puts the previous image back if the app does not come up healthy. A code change is finished when it is deployed, not when the build passes. Files matched by `.dockerignore` (`docs/`, root `*.md`, tests) do not change the image. Read [docs/deployment.md](docs/deployment.md) before deploying by hand, and then deploy only after the tests and the Docker build pass.

## Traps

- **Public repository.** No secrets and no real names anywhere, including tests, comments, docs and commit messages. Names of people and characters in examples are placeholders only: Alex, Sam, Marek. Scan the staged diff before each commit and make the scan gate the commit (`&&`, not `;`).
- **`SETUP.md` stays uncommitted**, and so does `.env`. Do not stage, quote or copy from either.
- **Never `docker rm -v` or `docker compose down -v`.** The `open-webui` volume holds every chat and setting.
- **Never run a bare `docker compose config`.** It prints the secret key read from `.env`. Use `docker compose config --quiet`.
- **In-flight video jobs are lost on redeploy.** The job registry is in process memory. `scripts/deploy.sh` waits for ComfyUI's queue; a deploy by hand must check it first.
- **The overlay model.** An edit to `main.py`, `config.py`, `utils/filter.py`, `utils/models.py`, `routers/pipelines.py` or any other upstream backend file outside `REPLACED` changes nothing in the app. `sh scripts/check_assembly.sh` lists the files in that state.
- **Do not rebuild a `docker run` command from `docker inspect` of the live container.** That once destroyed the container together with its environment. Build with `--pull=false`, as the scripts do.
- **Do not use upstream's helper scripts** (`run.sh`, `Makefile`, `run-compose.sh`, `confirm_remove.sh`). They would recreate the live container without its environment and mounts.
- **Do not open, render, download or inspect stored media, the owner's chats or the live database.** Change the code, try it on the throwaway instance, and let the owner check the result on the live app.
- **The host's `D:` drive is abandoned.** Never point a mount, script or setting at a `D:` path.
- **Commit each finished change on its own, and stage only the files you changed.** Never `git add -A` or `git add .`: another session may have work in progress. Start with `git status --short --branch`, read the current code before changing it, keep unrelated local changes, and never reset hard.

## Intentional behaviour, not bugs

- The first character profile attached to a chat is the primary persona and later ones are supporting characters. The owner's own persona is attached after the AI character.
- Memory recording is opt-in per chat, and the toggle is not remembered.
- Video from a regular chat is text-only. Video Studio drafting sends image metadata, never image bytes, to the chat model.
- The video job registry is in memory by design. It needs the app to run a single worker.

## Where things are written down

- [docs/README.md](docs/README.md): index of the fork's documents.
- [docs/deployment.md](docs/deployment.md): the live service, deploying, how the image is assembled, rollback.
- [docs/testing.md](docs/testing.md): every check and the throwaway instance.
- [docs/video-studio.md](docs/video-studio.md), [docs/comfyui-host.md](docs/comfyui-host.md): Video Studio, its API, the ComfyUI graph, and the host watchdog.
- [docs/game-master-design.md](docs/game-master-design.md), [docs/incoming-messages.md](docs/incoming-messages.md), [docs/connections.md](docs/connections.md).
- [docs/changes-2026-12-25.md](docs/changes-2026-12-25.md): where each area's logic lives after the review of that day.
- [docs/known-limitations.md](docs/known-limitations.md): open items.
- [docs/upstream-sync.md](docs/upstream-sync.md): the plan for a future sync with upstream.
