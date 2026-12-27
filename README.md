# freehand-acp-bridge

[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml)
[![Platform: Windows](https://img.shields.io/badge/platform-Windows%2010%2F11-0078D4.svg)](#requirements)
[![Latest release](https://img.shields.io/github/v/release/ashfsdd/freehand-acp-bridge?color=6f42c1)](https://github.com/ashfsdd/freehand-acp-bridge/releases)

**An ACP (Agent Client Protocol) stdio bridge that lets DS Bot and other ACP clients use the native Windows FreeHand CLI — no WSL required.**

License: MIT · Platform: Windows · Python: 3.10+ · Dependencies: none (standard library only)

> If you find this project useful, please consider giving it a Star — Issues and PRs are welcome too. Let's make this open-source project even better together.

中文文档：[README.zh-CN.md](README.zh-CN.md)

![How freehand-acp-bridge works: an ACP client such as DS Bot talks to bridge.py over stdio; bridge.py runs the native Windows FreeHand CLI per turn; FreeHand calls the Magpie gateway while the bridge reads the live model list from the gateway.](docs/assets/architecture.svg)

## Why this exists

FreeHand ships `freehand acp`, but it depends on Unix sockets and is not available on native Windows (WSL2 only). This bridge runs FreeHand in its headless mode (`freehand -p --json`) and converts its newline-delimited JSON events into ACP `session/update` notifications, so ACP clients on Windows — such as DS Bot in the DSH desktop app — can drive FreeHand directly.

The bridge does not include FreeHand or DS Bot, and it does not proxy model APIs. It only translates between the two sides over stdio.

## Features

- **ACP v1 over stdio** — `initialize`, `authenticate`, `session/new`, `session/load`, `session/set_config_option`, `session/prompt`, `session/cancel`, `session/close`, plus legacy `session/set_model` / `session/set_mode`.
- **Streaming progress** — model calls, retries and tool activity are sent as `agent_thought_chunk`; only the actual answer goes to the reply text.
- **Live model catalog** — reads the Magpie gateway's `/v1/models` (60 s cache), shows routing groups `group/*` and auto-routed models `auto/*`, and labels them free / metered from the pricing data. Adding a model in Magpie needs no code change.
- **Model switching** — the selected model is saved to the bridge's `config.json` and passed to FreeHand with `--model`; new sessions reuse it.
- **Persistent sessions** — the mapping between ACP sessions and FreeHand sessions is stored in `bridge-sessions.json`, so a restarted bridge can resume the same FreeHand conversation.
- **Isolated data directory** — a separate `bridge-home` keeps the bridge away from the FreeHand desktop app's config, sessions and locks.
- **Robust** — UTF-8 byte-level stdio (works even when the parent gives Python a non-UTF-8 pipe), atomic config writes, cancel acknowledgement within 3 seconds, concurrent-prompt guard, timeout watchdog, log redaction and rotation, and strict validation of model, mode and session ids.
- **Portable** — paths are auto-detected or configurable by environment variables; no user-specific paths are hard-coded.

## Requirements

- Windows 10/11 (developed and tested on Windows 11; other platforms may work but are untested)
- Python 3.10+ (tested with 3.12)
- FreeHand CLI installed (`freehand.exe`)
- An ACP client: DS Bot (local agent support in the DSH desktop app) or any other client that speaks ACP over stdio
- Optional: a Magpie local gateway providing `/v1/models` and model routing. Without it the bridge falls back to a local `models.json` snapshot, or shows only the current model.

Tested with: FreeHand 0.1.6 and 0.2.0, DS Bot 0.4.15, Python 3.12 on Windows 11.

## Quick start

1. Clone or copy this repository to any folder, for example `C:\Tools\freehand-acp-bridge`.
2. Open PowerShell in that folder and run:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install.ps1
   ```

   The script finds `freehand.exe`, creates the bridge data directory, writes a minimal `config.json` and `auth.json`, and prints the next steps. To register the agent in DS Bot automatically (close DSH / DS Bot first; pass `-Force` to override the running check):

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install.ps1 -RegisterDsBot
   ```

3. Or register manually: add an entry to DS Bot's custom local agents (`%USERPROFILE%\.dsh\bot\state.json` → `localAgents.custom`, or the DS Bot UI). See [`examples/ds-bot-local-agent.json`](examples/ds-bot-local-agent.json):

   ```
   command: C:\Path\To\Python\python.exe
   args:    ["C:\Tools\freehand-acp-bridge\bridge.py"]
   env:     FREEHAND_BIN=<full path to freehand.exe>
            FREEHAND_BRIDGE_HOME=<bridge data directory, optional>
   ```

4. Start a chat in DS Bot. The model picker is populated from the gateway; pick a model and send a message.

## How model selection works (low coupling)

```
Model provider API ──▶ Magpie (add provider / model / routing group) ──▶ GET /v1/models
                                                                  │
                                                                  ▼
                       FreeHand  ── freehand --json -p <prompt> --model <picked value> ──▶ that gateway
```

- To add or switch models later, configure **Magpie** only. As long as the model shows up in `/v1/models` as `group/*` or `auto/*`, it appears in DS Bot's picker within the 60 s cache (or after reopening the session). No bridge code changes are needed.
- The gateway URL comes from `api_base` in the bridge's `config.json` (default `http://127.0.0.1:3425/v1`) or from `FREEHAND_BRIDGE_GATEWAY_BASE`. For safety, plain `http://` is accepted only for loopback addresses; other hosts must use `https://`.
- Models from other providers that are not `group/*` or `auto/*` are hidden from the picker to keep it short. `session/set_model` can still set them for debugging.

## Environment variables

| Variable | Default | Description |
| --- | --- | --- |
| `FREEHAND_BIN` | auto-detected | Full path to `freehand.exe`. Detection order: this variable → sibling `..\FreeHand\.venv\Scripts\freehand.exe` → `PATH` → user folder |
| `FREEHAND_BRIDGE_HOME` | auto-derived | Bridge data directory. When unset: if system `FREEHAND_HOME` exists and is not `~/.freehand`, use its sibling `bridge-home`; otherwise `~/.freehand-acp-bridge` |
| `FREEHAND_BRIDGE_ENV_FILE` | `~/.dsh/.env` | Optional file to read `MAGPIE_GATEWAY_KEY` from |
| `FREEHAND_BRIDGE_GATEWAY_BASE` | `http://127.0.0.1:3425/v1` | Fallback only when `config.json` has no `api_base` |
| `FREEHAND_BRIDGE_TIMEOUT` | `600` | Seconds of silence before a turn is aborted and its process tree killed |
| `FREEHAND_BRIDGE_DEBUG` | off | Set to `1/true/yes/on` to write `bridge-debug.log` (redacted, 5 MB rotation) |
| `FREEHAND_BRIDGE_DEFAULT_MODEL` | `group/free-first` | Initial / fallback model |
| `FREEHAND_BRIDGE_PASS_PROVIDER_KEYS` | off | Set to `1/true/yes/on` to also pass `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `MAGPIE_API_BASE` to FreeHand |

> Note: system-level `FREEHAND_HOME` points to the FreeHand desktop app's data directory. The bridge deliberately does **not** use it directly, so it never shares config, sessions or locks with the desktop app.

## Bridge data directory (`bridge-home`)

| File | Purpose |
| --- | --- |
| `config.json` | Bridge-side FreeHand config (`api_base`, `model`, `gateway`, …); switching models updates `model` |
| `auth.json` | Gateway key (`api_keys.MAGPIE_GATEWAY_KEY`) |
| `models.json` | Fallback model cache; refreshed (merged) after every successful gateway fetch, keeping other providers' entries |
| `bridge-sessions.json` | Mapping from ACP sessions to FreeHand session, model, mode and working directory (latest 300 kept) |
| `bridge-debug.log` | Only written when `FREEHAND_BRIDGE_DEBUG` is on; no prompt text, secrets redacted |

Minimal `config.json` example: [`examples/config.example.json`](examples/config.example.json).

## Supported ACP methods

| Method | Notes |
| --- | --- |
| `initialize` | Returns protocol version, `loadSession: true`, `sessionCapabilities.load/close`, `promptCapabilities.image=false` |
| `authenticate` | No-op (FreeHand handles its own credentials) |
| `session/new` | Creates a session and returns `mode` and `model` `configOptions` |
| `session/load` | Restores a session (model, mode and FreeHand session id from `bridge-sessions.json`) |
| `session/set_config_option` | `configId="mode"` or `"model"`; invalid values are ignored and fall back to safe defaults |
| `session/prompt` | Runs `freehand --json -p <prompt> --model <model> [--resume <fh_session>]` and streams events back |
| `session/cancel` | Works as a notification (no id) or a request (with id); acknowledges the pending prompt with `stopReason: cancelled` within 3 s and kills the process tree asynchronously |
| `session/close` | Cancels any in-flight prompt and removes the session mapping |
| `session/set_model` / `session/set_mode` | Legacy client compatibility |

`session/prompt` accepts a string or an ACP content-block array; one message is limited to 16000 characters (Windows command-line limit).

## Permissions and security

- Supported modes: `read-only` (default), `workspace-write`, `danger-full-access`.
- **FreeHand has no sandbox.** `read-only` only prepends a soft instruction to the prompt ("do not write or modify files, and do not run commands with side effects"); it cannot technically prevent the model from using its shell or writing files. Do not treat it as a hard sandbox.
- The bridge passes the gateway key (`MAGPIE_GATEWAY_KEY`) to the FreeHand child process. Other provider keys (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `MAGPIE_API_BASE`) are **not** forwarded unless `FREEHAND_BRIDGE_PASS_PROVIDER_KEYS=1` is set.
- The bridge never logs prompt text by default; with `FREEHAND_BRIDGE_DEBUG=1` it logs lengths, model, event types and redacted 300-character snippets only.
- The bridge only forwards FreeHand's capabilities and is not responsible for actions FreeHand performs.

## Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| `session/new timed out` / `session/load timed out` | Older versions wrote Chinese text to a non-UTF-8 stdout and failed to answer; v7 uses UTF-8 byte-level stdio. If it still happens, check `bridge-debug.log` and make sure the bridge data directory is writable |
| Long waits, or `stalled: no activity` | The upstream model is retrying (quota or rate limit). Progress is now streamed as thought chunks so the client no longer goes silent for 10 minutes; check `[retry]` hints or your Magpie quota |
| Empty model list / stuck on "reading models" | Make sure the Magpie gateway is running at `http://127.0.0.1:3425` and the key in `auth.json` is correct; when the gateway is unreachable the bridge falls back to the cached `models.json` |
| Reply ends with `FreeHand 未完成：error` | The model or gateway returned an error. Usually quota or an unavailable model; switch models or wait for the quota to reset |
| Model switch has no effect | Only values from the picker are accepted; invalid values are ignored. Look for `SET_MODEL` in `bridge-debug.log` |
| Old conversation context is gone | The bridge data directory changed or FreeHand pruned the session; a new FreeHand session is started automatically and the bridge tells you |
| Manual bridge check | Run the tests below, or pipe ACP JSON-RPC lines into `bridge.py` directly |

For deeper debugging, set `FREEHAND_BRIDGE_DEBUG=1`, restart DS Bot, and read `bridge-home\bridge-debug.log`.

## Testing

```powershell
python -m unittest discover -s tests -v
```

The tests are offline: they start a mock model gateway on a random local port and drive the bridge over ACP exactly like DS Bot, without calling a real model or spending credits. A local FreeHand install is required (the suite is skipped otherwise).

Continuous integration: copy [`examples/github-actions-ci.yml`](examples/github-actions-ci.yml) to `.github/workflows/ci.yml` to run syntax checks and the test suite on GitHub Actions (pushing workflow files requires a token with the `workflow` scope).

## Known limitations

- Text only (`promptCapabilities.image=false`); no MCP server, terminal or filesystem ACP extensions.
- Relies on FreeHand's `--json` event stream; if FreeHand changes the event shape, the parser may need an update.
- Each user message starts one `freehand -p` process (continuations use `--resume`); cold start is about 1–3 seconds.
- `read-only` is a soft constraint only, as noted above.

## Repository layout

```
bridge.py               main program (single file, stdlib only)
freehand-acp.cmd        optional command-line wrapper (py -3 or FREEHAND_BRIDGE_PYTHON)
install.ps1             Windows install / DS Bot registration helper
examples/               configuration, DS Bot local-agent and CI template examples
docs/assets/            architecture diagram used in both READMEs
tests/                  offline unittest suite (bridge + helper tests)
.github/ISSUE_TEMPLATE/ issue forms and links to Discussions
CONTRIBUTING.md         contribution guide
SECURITY.md             how to report a security problem privately
README.md               English documentation (this file)
README.zh-CN.md         Chinese documentation (same content)
LICENSE                 MIT
```

## Contributing

Questions, client setup reports, issues and pull requests are all welcome!

- **Questions and setups**: start a [GitHub Discussion](https://github.com/ashfsdd/freehand-acp-bridge/discussions) — tell us which client you use, how you configured the bridge, and what you tried.
- **Issues**: please include your OS version, Python version, FreeHand version, DS Bot version, bridge version, and the steps to reproduce. For bridge problems, set `FREEHAND_BRIDGE_DEBUG=1` and attach the relevant (redacted) lines from `bridge-debug.log`. See [`CONTRIBUTING.md`](CONTRIBUTING.md).
- **Pull requests**: fork the repo, create a topic branch, run `python -m unittest discover -s tests -v`, and describe what changed and how you verified it. Keep `bridge.py` a single file with no third-party dependencies. If behavior changes, update both `README.md` and `README.zh-CN.md` so they stay in sync.
- **Never commit** credentials, tokens, personal paths, `bridge-home`, logs, or local state files.
- By contributing, you agree that your contributions are licensed under the MIT License.

If you find this project useful, please consider giving it a Star — Issues and PRs are welcome too. Let's make this open-source project even better together.

## License

[MIT](LICENSE)
