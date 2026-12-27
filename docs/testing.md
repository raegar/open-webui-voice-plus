# Testing and verification

Every check the fork has, and the throwaway instance for trying a change by hand. None of these touch the live container, its database or a paid provider.

## Verification commands

Run from the repository root in Git Bash. The repository's `.venv` cannot run the backend tests (it has no FastAPI); they run in a throwaway container made from the image, with no volumes and no network.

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

`npm run check` currently reports many unrelated pre-existing diagnostics in files such as RichTextInput and Sidebar; use the targeted Svelte check/output for Video Studio when needed. The Docker build is the important release verification. With the `npm install` layer cached it takes about two minutes, most of it the frontend build, which also fetches the Pyodide assets.

## What each script does

- `scripts/verify.sh` runs every step even if an earlier one fails, and exits 0 only if all passed: `scripts/check_assembly.sh`, `npx vitest run`, `scripts/test_backend.sh`, and with `--image <tag>` also `scripts/test_image.sh --boot <tag>`.
- `scripts/check_assembly.sh` assembles the backend on the host the way the image build does, without Docker, and checks the result. It needs the upstream commit named in the `Dockerfile` in the local repository; in a fresh clone it prints the `git fetch` command and reports SKIPPED.
- `scripts/test_backend.sh` starts a container from `open-webui-voice-plus:latest` (or `OWUI_TEST_IMAGE`) with no volumes and no network, installs this checkout's fork files over the image with `scripts/overlay_backend.py`, and runs pytest on `backend/open_webui/test/utils/`. The image's patched `main.py` and `config.py` stay as built, so a change to `scripts/patch_upstream.py` needs a rebuild before these tests see it.
- `scripts/test_image.sh [--boot] [image]` checks an image exactly as built: `scripts/check_image.py` inside it, and with `--boot` a start of the app and one request to each fork router (`scripts/smoke_image.py`).
- `scripts/test_deploy.sh` tests `scripts/deploy.sh` against a pretend `docker`; it deploys nothing.
- `scripts/dev_instance.sh start|requests|uploads|logs|stop` is the throwaway instance described above. `stop` removes the container and its data. It reaches no ComfyUI unless told to: `OWUI_DEV_FAKE_COMFYUI=30 sh scripts/dev_instance.sh start` runs a stand-in inside the container (`scripts/dev/mock_comfyui.py`) whose renders take that many seconds and return a few bytes, not a playable clip. That is enough to try Video Studio's queue, the Stop button and the deletion of uploaded files; `uploads` lists the stand-in's input folder. The first start after a rebuild can take longer than the three minutes the script waits; if it reports that the app did not come up, check `http://127.0.0.1:3111/health` again before looking for a fault.

Async backend tests use `@pytest.mark.anyio`; `pytest-asyncio` is not installed in the image.

Checks on the live service after a deploy are in [deployment.md](deployment.md#checks-after-a-deploy).
