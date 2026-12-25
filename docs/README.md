# Documentation

This folder holds the fork's own documents and three of upstream's. Start with [`CLAUDE.md`](../CLAUDE.md) at the repository root for the short version, and [`README.md`](../README.md) for what the fork is.

## The fork's documents

| Document                                       | What it covers                                                                                                                                              |
| ---------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [deployment.md](deployment.md)                 | The live service, deploying with `scripts/deploy.sh`, how the image is assembled from the pinned upstream image, rollback, and what earlier deploys taught. |
| [testing.md](testing.md)                       | Every check (`scripts/verify.sh` and its parts) and the throwaway instance.                                                                                 |
| [video-studio.md](video-studio.md)             | Video Studio: what the user sees, the API contract, what the code assumes about the ComfyUI graph, and a code map.                                          |
| [comfyui-host.md](comfyui-host.md)             | How ComfyUI is kept running on the host: the two scheduled tasks and the watchdog.                                                                          |
| [game-master-design.md](game-master-design.md) | The Game Master: design, decisions, and where the build differs.                                                                                            |
| [incoming-messages.md](incoming-messages.md)   | The endpoint that lets the owner's own agent write into a chat first.                                                                                       |
| [connections.md](connections.md)               | Why the OpenRouter preset and Nano-GPT connections are set up the way they are.                                                                             |
| [changes-2026-12-25.md](changes-2026-12-25.md) | Where each area's logic lives after the review of 2026-12-25.                                                                                               |
| [known-limitations.md](known-limitations.md)   | Known limitations and next work.                                                                                                                            |
| [upstream-sync.md](upstream-sync.md)           | How far the fork is from upstream and a staged plan for catching up.                                                                                        |

`filters/roleplay_context_condenser.py`, at the repository root, is the fork's standalone filter function. It is not part of the image; it is an Open WebUI filter function, added through the admin Functions page.

## Upstream's documents

[CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md) and [apache.md](apache.md) are upstream Open WebUI's and describe upstream's project, not this fork. They are kept unchanged.

## Where the old handover went

Until 2026-12-25 everything was in one file, `HANDOVER_CLAUDE.md`. It was split by subject, and that file is now a short index. The text as it was before the split is `git show 636882b0c:HANDOVER_CLAUDE.md`.

| Section of the old file                                                                                                                                                                                             | Now in                                                                                                                                     |
| ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------ |
| Mission                                                                                                                                                                                                             | [`README.md`](../README.md) (the fork section), [`CLAUDE.md`](../CLAUDE.md)                                                                |
| Current state                                                                                                                                                                                                       | [deployment.md](deployment.md#the-live-service)                                                                                            |
| Relevant commits                                                                                                                                                                                                    | Dropped; see below                                                                                                                         |
| User-visible behavior (Regular chat, Video Studio, Sending a chat scene to the studio, Voice references, Generation timeout, LoRA toggles and how to roll back, Not yet exposed: ref_image_size, Continuing a clip) | [video-studio.md](video-studio.md#user-visible-behavior)                                                                                   |
| Code map                                                                                                                                                                                                            | [video-studio.md](video-studio.md#code-map)                                                                                                |
| API contract                                                                                                                                                                                                        | [video-studio.md](video-studio.md#api-contract)                                                                                            |
| Incoming messages                                                                                                                                                                                                   | [incoming-messages.md](incoming-messages.md)                                                                                               |
| ComfyUI assumptions                                                                                                                                                                                                 | [video-studio.md](video-studio.md#comfyui-assumptions)                                                                                     |
| Autostart and crash watchdog                                                                                                                                                                                        | [comfyui-host.md](comfyui-host.md)                                                                                                         |
| OpenRouter preset connections, Nano-GPT connection                                                                                                                                                                  | [connections.md](connections.md)                                                                                                           |
| Verification commands                                                                                                                                                                                               | [testing.md](testing.md); the live checks are in [deployment.md](deployment.md#checks-after-a-deploy)                                      |
| Deployment, How the image is assembled                                                                                                                                                                              | [deployment.md](deployment.md)                                                                                                             |
| Legacy: manual run reconstruction (superseded)                                                                                                                                                                      | [deployment.md](deployment.md#appendix-the-old-manual-procedure-superseded), without the script                                            |
| Changes on 2026-12-25                                                                                                                                                                                               | [changes-2026-12-25.md](changes-2026-12-25.md), word for word; its closing sentence was updated afterwards and a Documentation entry added |
| Known limitations and next work                                                                                                                                                                                     | [known-limitations.md](known-limitations.md)                                                                                               |
| Safe working rules for Claude                                                                                                                                                                                       | [`CLAUDE.md`](../CLAUDE.md)                                                                                                                |

Dropped in the split:

- The list of five "relevant commits". `git log` has them.
- The PowerShell script of the old manual deploy, which rebuilt a `docker run` command from `docker inspect`. The lessons around it are kept; the script is in the revision named above.
- Instructions written for a different tool and machine layout in the old working rules (`apply_patch`, an ACL fallback, an unrelated workspace).
- The name of the host account in the scheduled-task table, replaced by a placeholder.

Corrected in the split, each checked against the code on 2026-12-25:

- Video Studio has four workflow modes, not three, and offers 15-second clips.
- The LoRA settings are a turbo checkbox and three choices (motion, style, detail), not two checkboxes.
- "The normal 1–2 minute generation" is gone; the measured figures are kept.
- `COMFYUI_VIDEO_TIMEOUT` is set by `docker-compose.yaml`, not by a deploy script.
- The API section lists every route of the video router, the LoRA and style fields, and the `chat_id` filter of the history. The history reads the caller's file rows through `_iter_user_file_rows`, not `Files.get_files_by_user_id`.
- The environment is not recovered from the running container: it is in `docker-compose.yaml`, and the secret key comes from the gitignored `.env`.
- In the limitations: reference mode takes voices as well as pictures; the router has tests; the generation response does carry an `id`.
- The note about what the video history holds is now a plain rule: do not open or render stored media.

## Upstream's project workflow diagram

This was the whole of this file in upstream Open WebUI.

[![](https://mermaid.ink/img/pako:eNq1k01rAjEQhv_KkFNLFe1N9iAUevFSRVl6Cci4Gd1ANtlmsmtF_O_N7iqtHxR76ClhMu87zwyZvcicIpEIpo-KbEavGjceC2lL9EFnukQbIGXygNye5y9TY7DAZTpZLsjXXVYXg3dapRM4hh9mu5A7-3hTfSXtAtJK21Tsj8dPl3USmJZkGVbebWNKD2rNOjAYl6HJHYdkNBwNpb3U9aNZvzFNYE6h8tFiSyZzBUGJG4K1dwVwTSYQrCptlLRvLt5dA5i2la5Ruk51Ux0VKQjuxPVbAwuyiuFlNgHfzJ5DoxtgqQf1813gnZRLZ5lAYcD7WT1lpGtiQKug9C4jZrrp-Fd-1-Y1bdzo4dvnZDLz7lPHyj8sOgfg4x84E7RTuEaZt8yRZqtDfgT_rwG2u3Dv_ERPFOQL1Cqu2F5aAClCTgVJkcSrojVWJkgh7SGmYhXcYmczkQRfUU9UZfQ4baRI1miYDl_QqlPg?type=png)](https://mermaid.live/edit#pako:eNq1k01rAjEQhv_KkFNLFe1N9iAUevFSRVl6Cci4Gd1ANtlmsmtF_O_N7iqtHxR76ClhMu87zwyZvcicIpEIpo-KbEavGjceC2lL9EFnukQbIGXygNye5y9TY7DAZTpZLsjXXVYXg3dapRM4hh9mu5A7-3hTfSXtAtJK21Tsj8dPl3USmJZkGVbebWNKD2rNOjAYl6HJHYdkNBwNpb3U9aNZvzFNYE6h8tFiSyZzBUGJG4K1dwVwTSYQrCptlLRvLt5dA5i2la5Ruk51Ux0VKQjuxPVbAwuyiuFlNgHfzJ5DoxtgqQf1813gnZRLZ5lAYcD7WT1lpGtiQKug9C4jZrrp-Fd-1-Y1bdzo4dvnZDLz7lPHyj8sOgfg4x84E7RTuEaZt8yRZqtDfgT_rwG2u3Dv_ERPFOQL1Cqu2F5aAClCTgVJkcSrojVWJkgh7SGmYhXcYmczkQRfUU9UZfQ4baRI1miYDl_QqlPg)
