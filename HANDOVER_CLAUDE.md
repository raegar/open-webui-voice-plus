# Claude handover

This file used to hold everything known about the fork. On 2026-12-25 it was split into one document per subject. It is kept as an index because older notes refer to it by name.

Start with [`CLAUDE.md`](CLAUDE.md). To deploy, run `sh scripts/deploy.sh` (`--dry-run` prints the plan first) and read [docs/deployment.md](docs/deployment.md); never use `docker rm -v`.

| Looking for                                                                                  | Now in                                                   |
| -------------------------------------------------------------------------------------------- | -------------------------------------------------------- |
| What this repository is, and the rules for working in it                                     | [`CLAUDE.md`](CLAUDE.md)                                 |
| The live service, deployment, rollback, how the image is assembled, the old manual procedure | [docs/deployment.md](docs/deployment.md)                 |
| Verification commands and the throwaway instance                                             | [docs/testing.md](docs/testing.md)                       |
| Video Studio: behaviour, API contract, ComfyUI assumptions, code map                         | [docs/video-studio.md](docs/video-studio.md)             |
| ComfyUI autostart and crash watchdog                                                         | [docs/comfyui-host.md](docs/comfyui-host.md)             |
| Incoming messages                                                                            | [docs/incoming-messages.md](docs/incoming-messages.md)   |
| OpenRouter preset connections and Nano-GPT                                                   | [docs/connections.md](docs/connections.md)               |
| Changes on 2026-12-25                                                                        | [docs/changes-2026-12-25.md](docs/changes-2026-12-25.md) |
| Known limitations and next work                                                              | [docs/known-limitations.md](docs/known-limitations.md)   |
| Game Master                                                                                  | [docs/game-master-design.md](docs/game-master-design.md) |
| Syncing with upstream                                                                        | [docs/upstream-sync.md](docs/upstream-sync.md)           |

[docs/README.md](docs/README.md) has a table of where each section of the old file went, and lists what was corrected or dropped on the way. The text before the split is `git show 636882b0c:HANDOVER_CLAUDE.md`.
