# Provider connections

How the OpenRouter and Nano-GPT connections are set up, and why. None of this is in a versioned file: it lives in the app's config database, so this document is the only record of the reasoning. It holds no keys.

## OpenRouter preset connections

Several OpenRouter presets are wired into chat, all on one connection — `@preset/deep-seek-rp` and `@preset/deep-seek-rpx` (DeepSeek V3.2), `@preset/glmrp` (GLM 5.2), `@preset/mimo-rpx` (MiMo V2.5), `@preset/gemma-rpx` (Gemma 4 31B) and others added through the admin UI. OpenRouter accepts a preset as the model string in the form `@preset/<slug>` or `<provider>/<model>@preset/<slug>`, and OWUI forwards the model string verbatim, stripping only a configured `prefix_id`.

They live on a **second** OpenRouter connection whose `model_ids` list holds nothing but the preset strings. This matters: when a connection's `model_ids` is non-empty, `get_all_models` stops calling `/models` for that connection and synthesises the list from those strings alone (`backend/open_webui/routers/openai.py`). Adding a preset to the existing catalogue connection would collapse OpenRouter down to that one entry. The catalogue connection keeps an empty `model_ids`; the preset connection carries the same base URL and key. New presets are appended to the preset connection's list rather than given a connection of their own.

A model id must appear in `request.app.state.OPENAI_MODELS` or `/chat/completions` returns 404, so a Workspace model whose `base_model_id` is an unregistered preset string will not work by itself.

**This configuration lives only in the config DB**, not in `docker-compose.yaml` or any versioned file — the same exposure as the environment loss described in [deployment.md](deployment.md#lessons-from-earlier-deploys). Prefer the admin UI. If you must edit directly: back up `webui.db` with SQLite's backup API, stop the container, edit the single `config` row from a throwaway container mounting the `open-webui` volume, then `docker compose up -d`. Editing while the container is running risks the live in-memory config being written back over the change.

OpenRouter applies request-level fields over preset fields, so OWUI Advanced Params set on these models override whatever the preset specifies — leave them at default. The fork's `character_personality` system-message injection likewise takes precedence over a preset's own system prompt.

## Nano-GPT connection

Nano-GPT (`https://nano-gpt.com/api/v1`) was added on 2026-11-10 as a fallback for when OpenRouter credit runs out. It is OpenAI-compatible and streams reasoning in `delta.reasoning`, which the middleware already reads. Like the OpenRouter connections, it is configured only in the config DB.

- **`prefix_id` is `nano`.** Nano-GPT uses the same `provider/model` ids as OpenRouter (`deepseek/deepseek-v3.2`, `xiaomi/mimo-v2.5`, …). Without a prefix the two connections collide and one hides the other. Its models therefore appear as `nano.<id>`.
- **`model_ids` is pinned.** Nano-GPT's `/models` sometimes takes 8–10 s, and OWUI gives up on a model list at 10 s (`AIOHTTP_CLIENT_TIMEOUT_MODEL_LIST`). When it times out, every `nano.` model disappears until the next refresh, and chats on them fail with 400. A non-empty `model_ids` skips the fetch. Add new models to that list in the admin UI.
- **The key is set to Zero Data Retention only.** Models without a ZDR route, such as `google/gemini-4-argon`, return 403 and are missing from the key's `/models` list, although they appear in the public list. The fix is the key's Data Retention setting at nano-gpt.com/api/keys, not anything in OWUI.

## Task model

The clothing tracker (`src/lib/utils/characterState.ts`) runs after every reply in a chat with characters attached. It uses the task model from Admin Settings > Interface, local or external to match the chat's model, like titles and tags do. With no task model set, it goes to the chat's own model.

## Pipelines server key

The `pipelines` container (port 9099, where the persistent memory filter runs) was made by hand, not by `docker-compose.yaml`. Until 2026-12-27 it ran on the Pipelines project's published default key and its port is open to the local network, so anyone on that network could have used it.

Its key is now a random one kept in `/.env` inside the container (`PIPELINES_API_KEY=…`, mode 600). The same key is entered in Open WebUI under Admin Panel → Settings → Connections, on the connection that points at port 9099. The key is not written anywhere in this repository.

Things to know before touching it:

- **The file must be `/.env`, not `/app/.env`.** The server's `config.py` finds a `.env` by walking up from `/app`, so it reads either. The memory library's settings also read `/app/.env` and refuse any setting they do not know, so a key placed there stops the memory filter loading: the server then moves the filter's file into `/app/pipelines/failed/` and logs nothing. To recover, move the file back to `/app/pipelines/` and restart the container.
- **The file is in the container's writable layer.** Recreating the container loses it, the server falls back to the published default key, and Open WebUI's requests are refused (401) until the two match again. The same recreation would lose the memory library installed in that layer.
- **To change the key**, write a new `/.env`, run `docker restart pipelines`, and enter the new key in Open WebUI. Check afterwards that `GET /models` with the key lists `persistent_memory_filter` and that the old key answers 401.
- Port 9099 is still published on every interface. A firewall rule, or a container recreated to publish on `127.0.0.1` only, would close that.
