# Deployment

How the fork runs, how to deploy a change, how the image is put together, and what earlier deploys taught. No secret belongs in this document.

## The live service

- Repository: `C:\AI\open-webui-voice-plus`
- Branch: `main`, pushed to `origin` (a public GitHub repository: scan for secrets and real character data before every push).
- Live UI: `http://127.0.0.1:3000`
- Live container: `open-webui`, image `open-webui-voice-plus:latest`, port `3000:8080`, restart policy `always`, with a health check that `scripts/deploy.sh` waits on.
- Container mounts: named volume `open-webui` → `/app/backend/data` (user data), bind `E:/Development/productivity/sweet-mail-biscuits` → `/app/sweetmail`, and bind `C:/AI/persistent-ai-memory/.ai_memory` → `/app/ai_memory` (the memory pipeline's database, read by the Memories page), and bind `C:/AI/ComfyUI-H3/input` → `/app/comfyui_input` (ComfyUI's input folder, so the app can delete the reference files it uploads there; see [video-studio.md](video-studio.md)).
- Storage: the `D:` drive was failing with write errors and the development tree was migrated to `E:`. Stale copies still exist on `D:`, so never point a mount, script, or config at a `D:` path. The repository itself remains on `C:`; there is no `E:\AI`.
- ComfyUI/MiniMax-H3: host `http://127.0.0.1:8188`; from Docker use `http://host.docker.internal:8188`. It is a native install kept running by a watchdog; see [comfyui-host.md](comfyui-host.md).
- Environment: every setting is in `docker-compose.yaml`, except `WEBUI_SECRET_KEY`, which compose reads from the gitignored `.env`. `.env.example` shows the one line it needs. Do not recover settings by inspecting the running container; see [Lessons from earlier deploys](#lessons-from-earlier-deploys).
- The app runs single-user, with one worker and SQLite. The video job registry is in process memory, so replacing the container drops any video job that is queued or rendering.
- The host paths, the `open-webui` volume and the time zone in `docker-compose.yaml` are this machine's. On another machine, adapt the binds and create the volume first (`docker volume create open-webui`).

## Deploying

Every code change ends with a rebuild and redeploy; a passing `npm run build` is not the finish line.

**Use `docker compose up -d`.** `docker-compose.yaml` is the source of truth: it pins the image, the external `open-webui` volume, the two bind mounts, the restart policy, and the environment including `COMFYUI_VIDEO_TIMEOUT`. `WEBUI_SECRET_KEY` is the one value it does not hold: compose reads it from the gitignored `.env` beside the file and refuses to start without it.

```sh
sh scripts/deploy.sh --dry-run    # prints the plan, changes nothing
sh scripts/deploy.sh
```

`scripts/deploy.sh` tags the running image `open-webui-voice-plus:rollback-<date>-<time>`, builds `:candidate`, runs `scripts/verify.sh --image` on it, waits for ComfyUI's queue to be empty (a redeploy drops video jobs in flight), tags the candidate `:latest`, runs `docker compose up -d`, waits for the health check, and puts the rollback image back if the new one is not healthy. Exit 0 means deployed, 1 means not deployed or rolled back with the old version running, 2 means the rollback failed too. It keeps the five newest `rollback-*` tags. The manual equivalent is:

```powershell
docker build --pull=false -t open-webui-voice-plus:latest .
docker compose up -d
```

Hand-made tags such as `pre-<date>` are never removed by the script; prune those by hand.

Files matched by `.dockerignore` are not part of the build: `docs/`, root-level `*.md`, the tests and the shell scripts under `scripts/`. A change to those alone gives the same image, so it needs no deploy.

## Rules that protect the data

- Never use `docker rm -v` or `docker compose down -v`: the `open-webui` volume contains user data. Plain `docker rm` never touches a named volume.
- Never run a bare `docker compose config`: it prints the interpolated `WEBUI_SECRET_KEY`. Use `docker compose config --quiet`, as `scripts/deploy.sh` does, or `docker compose config --services`.
- Do not use upstream's helper scripts in this repository (`run.sh`, `Makefile`, `run-compose.sh`, `confirm_remove.sh`). `run.sh` removes the container named `open-webui` and starts one without the environment or the bind mounts, and `confirm_remove.sh` runs `docker compose down -v`.
- Build with `--pull=false`, as the script does.
- Confirm the exact container and mounts with `docker inspect` before any destructive operation.

## How the image is assembled

The image is upstream Open WebUI 0.8.12, pinned by digest in the `Dockerfile` (`BASE_IMAGE`, `UPSTREAM_REV`), with the frontend rebuilt from `src/` and the backend changed by two scripts:

- `scripts/overlay_backend.py` installs every file under `backend/open_webui/utils/`, `models/` and `routers/` that upstream does not have, plus the upstream files named in its `REPLACED` list (`utils/middleware.py`, `routers/auths.py` and others). **A new fork module needs no Dockerfile line. An edit to any other upstream backend file in this checkout (`main.py`, `config.py`, `utils/filter.py`, `utils/models.py`, `routers/pipelines.py`) is not live** unless it is added to `REPLACED` or made as a patch.
- `scripts/patch_upstream.py` edits upstream's `main.py` and `config.py` in place. Each edit needs an anchor line that occurs exactly once, or the build stops. A new router is one line in its `ROUTERS` table.
- `scripts/check_image.py` is the last build step: the build fails if a patched line is missing, an import between fork and upstream code names something that does not exist, `open_webui.main` does not import, or a fork router is not registered.

`scripts/check_assembly.sh` checks the same things on the host without Docker. To move to a newer upstream base, change both `Dockerfile` args, then run `scripts/check_assembly.sh --write-upstream-list` and `--write-expected`. Upstream is far ahead (0.14.x) and a move is a port, not a merge: the replaced files descend from 0.8.2 to 0.8.10 and there is a one-way chat migration at 0.13.5.

The base image is `ghcr.io/open-webui/open-webui@sha256:b8095f79a6a8ffad8f830bdacc9b5b0aef805689b31bca0b065cc2424d3cfaeb`: upstream 0.8.12, revision `9bd84258d09eefe7bf975878fb0e31a5dadfe0f8`, built 2026-03-27. The build stops at once if the base reports another revision. The upstream tag `v0.8.12` is a different build with a different digest, so do not swap the digest for the tag.

Three things follow from the base being newer than the source tree, which is upstream 0.8.10 (`e4e69a10e`) plus the fork:

- For a backend file the image keeps (anything outside the overlay's lists), what runs is upstream's 0.8.12 copy. Read it with `git show 9bd84258d:backend/open_webui/<path>`. A fresh clone does not have that commit; `scripts/check_assembly.sh` prints the `git fetch` command.
- The fork's change to an upstream file is `git diff -w e4e69a10e -- <path>`.
- The files in `REPLACED` are whole copies that descend from 0.8.10 or earlier, so they replace the image's 0.8.12 versions and drop what upstream changed in between. [upstream-sync.md](upstream-sync.md) lists what is lost.

A registry may stop serving an old digest that no tag points at, and the local image cache is otherwise the only copy of the base. Keep one outside Docker: `docker save <image id of the base> -o <file>`. An image restored with `docker load` has no digest, so tag it and build with `--build-arg BASE_IMAGE=<that tag>`, as the comment at the top of the `Dockerfile` says.

## Lessons from earlier deploys

**`docker compose up -d` consumes a container you renamed for rollback.** The safety pattern in the old manual procedure ([appendix](#appendix-the-old-manual-procedure-superseded)) — rename `open-webui` to `open-webui-rollback` before starting the replacement — does not survive a compose deploy. Compose matches containers by its own project/service labels rather than by name, so it finds the renamed container, reports `Container open-webui-rollback Recreated`, removes it, and creates the new `open-webui`. The rollback is gone before the replacement is proven. Building `:latest` also overwrites the previous image tag, so the old image is no longer addressable either, and rolling back means checking out the previous commit and rebuilding. `scripts/deploy.sh` avoids both problems by tagging the running image before it builds.

For a deploy where you actually want a fallback, tag the running image under a distinct name _before_ building:

```powershell
docker tag open-webui-voice-plus:latest open-webui-voice-plus:pre-<date>
docker build --pull=false -t open-webui-voice-plus:latest .
docker compose up -d
```

**Do not rebuild the run command from `docker inspect` of the live container.** That pattern was used for a long stretch of this project and it destroyed the container once: overriding an env var by filtering the flat argument array removed a value string but left its `--env` flag orphaned, which shifted every later argument until Docker read one as an image name. The container had already been removed by then, and the rollback container no longer existed, so the service went down with its entire environment — 40 variables that lived nowhere else — lost. It was recoverable only because `docker-compose.yaml` happened to hold the custom values, `WEBUI_SECRET_KEY` among them, so sessions survived.

Two lasting lessons: the environment must live in a versioned file rather than only inside a running container, and any deploy that removes the current container before the replacement is proven needs a rollback that is verified to exist first.

## Checks after a deploy

`scripts/deploy.sh` waits for the health check itself. Useful live checks after deployment:

```powershell
docker inspect open-webui --format '{{.State.Health.Status}}'
Invoke-WebRequest http://127.0.0.1:3000/health
docker exec open-webui python -c "import urllib.request; print(urllib.request.urlopen('http://host.docker.internal:8188/system_stats',timeout=10).status)"
```

The authenticated history smoke test should verify that `/api/v1/videos/history` returns at least one user-owned video with a URL when the account has generated media. Do not print tokens or secret environment values.

A broken bind mount still yields a healthy container, so check the binds as well:

```powershell
docker exec open-webui sh -c 'ls /app/sweetmail | wc -l'
docker exec open-webui sh -c 'echo ok > /app/sweetmail/.write-test && rm /app/sweetmail/.write-test && echo writable'
```

## Appendix: the old manual procedure (superseded)

Until compose became the source of truth, a deploy rebuilt the image and then reconstructed the `docker run` command from `docker inspect` of the running container, renaming the old container to `open-webui-rollback` first. Do not do this now: [Lessons from earlier deploys](#lessons-from-earlier-deploys) explains what it cost. The PowerShell script itself is not reproduced here; it is in `git show 636882b0c:HANDOVER_CLAUDE.md` under "Legacy: manual run reconstruction". What it taught is kept, because the same traps apply to any hand-built `docker run`.

Three things make a naive “preserve everything from `docker inspect`” loop wrong.

**Multiline env values.** `IMAGE_PROMPT_GENERATION_PROMPT_TEMPLATE` contains newlines. Passing it as `--env <literal=value>` makes PowerShell/Docker split the value and try to pull an image named `detailed:latest`. Pass any multiline value through the process environment and reference it by name only. Detect these by value rather than hardcoding the one known name, so a second multiline variable does not reintroduce the bug.

**Bind sources are VM paths, not host paths.** `docker inspect` reports binds as `/run/desktop/mnt/host/<drive>/...` (the Docker Desktop VM view). Feeding that straight back into `docker run -v` risks creating a fresh empty directory inside the VM instead of re-binding the real host folder. Translate it back to `<DRIVE>:/...` first.

**The `D:` drive is dead.** `D:` was failing with write errors and the development tree was migrated to `E:`. Stale copies remain on `D:`, so a `D:` path can pass `Test-Path` while being abandoned. Any inherited bind still pointing at `D:` must be remapped to its `E:` equivalent, and the deploy must abort if that equivalent is missing. This is the trap that matters most: the old container carried a `D:` bind for `/app/sweetmail`, and faithfully “preserving the mounts” silently recreated it on every deploy. Verify each bind source exists before starting the container.

`docker update --restart=no open-webui-rollback` is not optional. The rollback inherits `--restart always`, and Docker restarts `always` containers when the daemon starts back up — a Docker Desktop restart would otherwise race the live container for port 3000.

Keep `open-webui-rollback` until the new container is confirmed healthy and the UI/API are usable. Only then remove it, with plain `docker rm open-webui-rollback`.

Never use `docker rm -v` here: the `open-webui` volume contains user data. Plain `docker rm` never touches a named volume, so replacing a just-created container in place is safe. If the new container fails, stop/remove only the failed replacement, rename `open-webui-rollback` back to `open-webui`, restore its restart policy, and start it. Confirm the exact container and mounts with `docker inspect` before any destructive operation.
