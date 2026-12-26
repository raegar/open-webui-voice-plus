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
