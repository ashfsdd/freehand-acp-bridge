# freehand-acp-bridge

[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml)
[![Platform: Windows](https://img.shields.io/badge/platform-Windows%2010%2F11-0078D4.svg)](#requirements)
[![Latest release](https://img.shields.io/github/v/release/ashfsdd/freehand-acp-bridge?color=6f42c1)](https://github.com/ashfsdd/freehand-acp-bridge/releases)
[![CI](https://github.com/ashfsdd/freehand-acp-bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/ashfsdd/freehand-acp-bridge/actions/workflows/ci.yml)

**A reusable FreeHand adapter for any agent on Windows: ACP stdio (DS Bot, DSH, Zed, ...), an MCP server, or a one-shot CLI — driving the native Windows FreeHand CLI, no WSL required.**

License: MIT · Platform: Windows · Python: 3.10+ · Dependencies: none (standard library only)

> If you find this project useful, please consider giving it a Star — Issues and PRs are welcome too. Let's make this open-source project even better together.

中文文档：[README.zh-CN.md](README.zh-CN.md)

![How freehand-acp-bridge works: an ACP client such as DS Bot talks to bridge.py over stdio; bridge.py runs the native Windows FreeHand CLI per turn; FreeHand uses your own provider or endpoint, and the bridge can optionally read a model list from that OpenAI-compatible endpoint.](docs/assets/architecture.svg)

## Why this exists

FreeHand ships `freehand acp`, but it depends on Unix sockets and is not available on native Windows (WSL2 only). This bridge runs FreeHand in its headless mode (`freehand -p --json`) and converts its newline-delimited JSON events into ACP `session/update` notifications, so ACP clients on Windows — such as DS Bot in the DSH desktop app — can drive FreeHand directly.

The bridge does not include FreeHand or DS Bot, does not proxy or resell model APIs, and has **no preferred provider**. It uses whatever account, API key or endpoint you already configured in FreeHand.

## Features

- **ACP v1 over stdio** — `initialize`, `authenticate`, `session/new`, `session/load`, `session/set_config_option`, `session/prompt`, `session/cancel`, `session/close`, plus legacy `session/set_model` / `session/set_mode`.
- **Three entrypoints, one FreeHand plumbing** — besides the default ACP agent, run `python bridge.py mcp` for an MCP stdio server (`freehand_run`, `freehand_list_models`) or `python bridge.py ask "<task>"` for a one-shot CLI (`--cwd`, `--model`, `--session`, `--json`, `--list-models`). Nothing in the bridge depends on DS Bot.
- **Works with your existing FreeHand setup** — FreeHand account sign-in, OpenAI / Anthropic API keys, or any OpenAI-compatible endpoint, local or remote. The installer copies your existing FreeHand config and credentials into the bridge's isolated data directory, so there is no separate account or gateway to create.
- **Model picker without lock-in** — collects models from an explicit `FREEHAND_BRIDGE_MODELS` list, your active FreeHand connection's saved model list, an optional OpenAI-style `GET <api_base>/models` call, FreeHand's cached model list, and the current model. All of these are optional: with no list the picker still shows the current model, and with no model configured the bridge lets FreeHand use its own default.
- **Model switching** — the selected model is saved to the bridge's `config.json` (top-level `model` and the active connection's `model`) and passed to FreeHand with `--model`; new sessions reuse it.
- **Streaming progress** — model calls, retries and tool activity are sent as `agent_thought_chunk`; only the actual answer goes to the reply text.
- **Persistent sessions** — the mapping between ACP sessions and FreeHand sessions is stored in `bridge-sessions.json`, so a restarted bridge can resume the same FreeHand conversation.
- **Isolated data directory** — a separate `bridge-home` keeps the bridge away from the FreeHand desktop app's config, sessions and locks.
- **Robust** — UTF-8 byte-level stdio (works even when the parent gives Python a non-UTF-8 pipe), atomic config writes, cancel acknowledgement within 3 seconds, concurrent-prompt guard, timeout watchdog, log redaction and rotation, and strict validation of model, mode and session ids.
- **Portable** — paths are auto-detected or configurable by environment variables; no user-specific paths are hard-coded.

## Requirements

- Windows 10/11 (developed and tested on Windows 11; other platforms may work but are untested)
- Python 3.10+ (tested with 3.12)
- FreeHand CLI installed (`freehand.exe`) and already set up with whatever model access you use: `freehand login` (ChatGPT account), `freehand login openai` / `freehand login anthropic`, `freehand login --key-env NAME`, or a custom OpenAI-compatible endpoint in FreeHand
- An ACP client that speaks ACP over stdio (DS Bot in the DSH desktop app, DSH, Zed, ...), or an MCP client (`python bridge.py mcp`), or simply a shell (`python bridge.py ask`)
- Optional: if your endpoint is OpenAI-compatible and serves `GET /v1/models`, the bridge can read the model list from it. Without that, use FreeHand's saved/cached list or set `FREEHAND_BRIDGE_MODELS`.

Tested with: FreeHand 0.1.6 and 0.2.0, DS Bot 0.4.15, Python 3.12 on Windows 11.

## Quick start

1. Make sure FreeHand itself works in a terminal (`freehand --version`). If you have not configured it yet, run `freehand login` or set up your provider / endpoint in FreeHand first.
2. Clone or copy this repository to any folder, for example `C:\Tools\freehand-acp-bridge`.
3. Open PowerShell in that folder and run:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install.ps1
   ```

   The script finds `freehand.exe`, creates the isolated bridge data directory, copies your existing FreeHand `config.json`, `auth.json` and `models.json` into it (only when those files are missing, so existing bridge settings are kept), and prints the next steps. Your provider, account and keys stay the same. If FreeHand has no config yet, the script explains how to configure it and stops. To register the agent in DS Bot automatically (close DSH / DS Bot first; pass `-Force` to override the running check):

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install.ps1 -RegisterDsBot
   ```

4. Or register manually: add an entry to DS Bot's custom local agents (`%USERPROFILE%\.dsh\bot\state.json` → `localAgents.custom`, or the DS Bot UI). See [`examples/ds-bot-local-agent.json`](examples/ds-bot-local-agent.json):

   ```
   command: C:\Path\To\Python\python.exe
   args:    ["C:\Tools\freehand-acp-bridge\bridge.py"]
   env:     FREEHAND_BIN=<full path to freehand.exe>
            FREEHAND_BRIDGE_HOME=<bridge data directory, optional>
   ```

5. Start a chat in DS Bot. The model picker uses the models from your FreeHand setup; pick one (or keep the default) and send a message.

## Use from other agents (ACP / MCP / CLI)

The bridge has no DS Bot dependency. Pick the entrypoint that matches your agent:

| Your agent | Connect it with | Mode |
| --- | --- | --- |
| Any ACP client (DS Bot, DSH, Zed, ...) | run `python bridge.py` (default, ACP over stdio) | ACP v1 |
| Any MCP client (Claude Code, Codex, Cursor, ...) | register `python bridge.py mcp` as a stdio MCP server; tools: `freehand_run`, `freehand_list_models` | MCP stdio |
| Anything that can run shell commands | `python bridge.py ask "<task>" [--cwd DIR] [--model M] [--session ID] [--json]` | one-shot CLI |

MCP example — [`examples/mcp-server.json`](examples/mcp-server.json):

```json
{
  "mcpServers": {
    "freehand": {
      "command": "python",
      "args": ["C:\\Tools\\freehand-acp-bridge\\bridge.py", "mcp"],
      "env": {
        "FREEHAND_BIN": "C:\\Path\\To\\freehand.exe",
        "FREEHAND_BRIDGE_HOME": "C:\\Users\\You\\.freehand-acp-bridge"
      }
    }
  }
}
```

CLI examples:

```powershell
python bridge.py ask "summarize README.md in one line" --cwd D:\work
python bridge.py ask "continue the same task" --session 20261230-023746-3a4eed
python bridge.py ask --list-models
```

`freehand_run` returns the reply text plus `structuredContent.session_id`; pass that value back as `session_id` on the next call to continue the same FreeHand conversation. MCP and CLI modes share the ACP mode's model resolution, bridge data directory (`FREEHAND_BRIDGE_HOME`), timeouts and FreeHand binary detection. MCP mode takes text tasks only (no image blocks); ACP mode accepts images.

## How model selection works (no provider lock-in)

```
FreeHand config (bridge-home/config.json)           optional GET <api_base>/models
  model, provider, api_key_env, endpoint      ◀──   / FREEHAND_BRIDGE_MODELS
                 │
                 ▼
   bridge.py picker (60 s cache, no provider-specific logic)
   1. FREEHAND_BRIDGE_MODELS (explicit list)
   2. saved model list of the active FreeHand connection
   3. OpenAI-compatible GET <api_base>/models
   4. FreeHand's cached models.json
   5. current model from config.json
                 │  --model <picked value>  (omitted when no model is known)
                 ▼
   freehand --json -p <prompt>  →  your own provider / endpoint
```

- To change models, change them in FreeHand's own settings or in `bridge-home/config.json`; if your provider does not expose a model list, set `FREEHAND_BRIDGE_MODELS=model-a,model-b`. No bridge code changes are needed.
- Live discovery is optional and only uses an OpenAI-compatible `GET <base>/models`. The base comes from `api_base` or `gateway.api_base` in `config.json` (skipped for providers such as Anthropic that need different `/models` headers); override it with `FREEHAND_BRIDGE_MODELS_BASE`. The bearer key is `FREEHAND_BRIDGE_MODELS_KEY` if set, otherwise the value of the `api_key_env` your config names (from the environment or `auth.json`). Plain `http://` is accepted only for loopback addresses; other hosts need `https://`; redirects are not followed.
- `FREEHAND_BRIDGE_MODEL_FILTER` is an optional regular expression to shorten a long model list. It can also be set per-install in `config.json` as `"acp_bridge": {"model_filter": "..."}` (the environment variable takes precedence and applies to every model source); the config-file filter only trims discovered/saved lists and never the explicit `FREEHAND_BRIDGE_MODELS` list, which is used verbatim. The selected value is saved to `config.json` and passed to FreeHand as `--model`.

## Environment variables

| Variable | Default | Description |
| --- | --- | --- |
| `FREEHAND_BIN` | auto-detected | Full path to `freehand.exe`. Detection order: this variable → sibling `..\FreeHand\.venv\Scripts\freehand.exe` → `PATH` → user folder |
| `FREEHAND_BRIDGE_HOME` | auto-derived | Bridge data directory. When unset: if system `FREEHAND_HOME` exists and is not `~/.freehand`, use its sibling `bridge-home`; otherwise `~/.freehand-acp-bridge` |
| `FREEHAND_BRIDGE_ENV_FILE` | none | Optional `.env` file (`KEY=VALUE` lines) for credentials referenced by your FreeHand config, such as `api_key_env`; useful when the client starts the bridge with a clean environment |
| `FREEHAND_BRIDGE_MODELS` | none | Comma-separated model IDs for the picker; useful when your provider has no `/v1/models` endpoint or you want a short fixed list |
| `FREEHAND_BRIDGE_MODELS_BASE` | from `config.json` | Base URL for optional OpenAI-compatible `GET <base>/models` discovery (the old name `FREEHAND_BRIDGE_GATEWAY_BASE` is still accepted) |
| `FREEHAND_BRIDGE_MODELS_KEY` | from `config.json` | Bearer key for model discovery; defaults to the environment variable or `auth.json` entry named by your config's `api_key_env` |
| `FREEHAND_BRIDGE_MODEL_FILTER` | from `config.json` (`acp_bridge.model_filter`) | Optional regular expression; only matching model IDs or names appear in the picker; this environment variable overrides the config setting and also filters `FREEHAND_BRIDGE_MODELS` (the config-file value does not) |
| `FREEHAND_BRIDGE_DEFAULT_MODEL` | none | Fallback model when `config.json` has no `model` |
| `FREEHAND_BRIDGE_TIMEOUT` | `600` | Seconds of silence before a turn is aborted and its process tree killed |
| `FREEHAND_BRIDGE_DEBUG` | off | Set to `1/true/yes/on` to write `bridge-debug.log` (redacted, 5 MB rotation) |
| `FREEHAND_BRIDGE_PASS_PROVIDER_KEYS` | off | Set to `1/true/yes/on` to also forward `OPENAI_API_KEY` and `ANTHROPIC_API_KEY` when the active config does not name them |

> Note: system-level `FREEHAND_HOME` points to the FreeHand desktop app's data directory. The bridge deliberately does **not** use it directly, so it never shares config, sessions or locks with the desktop app.

## Bridge data directory (`bridge-home`)

| File | Purpose |
| --- | --- |
| `config.json` | FreeHand settings used by the bridge (`provider`, `model`, `api_base`, `api_key_env`, `gateway`, `connections`, …), plus optional `"acp_bridge": {"model_filter": "..."}`. Switching models updates `model` and the active connection's `model`. |
| `auth.json` | FreeHand credentials: copied from your FreeHand data directory on first install, or saved with `freehand login` while `FREEHAND_HOME` points at `bridge-home`. There is no bridge-specific key. |
| `models.json` | FreeHand's cached model list; read as a fallback for the picker and never overwritten by the bridge. |
| `bridge-models.json` | Last successful `GET /models` response, used when the endpoint is offline. |
| `bridge-sessions.json` | Mapping from ACP sessions to FreeHand session, model, mode and working directory (latest 300 kept) |
| `bridge-debug.log` | Only written when `FREEHAND_BRIDGE_DEBUG` is on; no prompt text, secrets redacted |

Minimal `config.json` example: [`examples/config.example.json`](examples/config.example.json). `install.ps1` copies your existing FreeHand config automatically; the example is for a custom setup. For a saved key, use `freehand login --key-env MY_API_KEY` with `FREEHAND_HOME` set to `bridge-home`, export `MY_API_KEY`, or put it in `FREEHAND_BRIDGE_ENV_FILE`.

## Supported ACP methods

| Method | Notes |
| --- | --- |
| `initialize` | Returns protocol version, `loadSession: true`, `sessionCapabilities.load/close`, `promptCapabilities.image=true` |
| `authenticate` | No-op (FreeHand handles its own credentials) |
| `session/new` | Creates a session and returns `mode` and (when a model is known) `model` `configOptions` |
| `session/load` | Restores a session (model, mode and FreeHand session id from `bridge-sessions.json`) |
| `session/set_config_option` | `configId="mode"` or `"model"`; invalid values are ignored and fall back to safe defaults |
| `session/prompt` | Runs `freehand --json -p <prompt> [--model <model>] [--resume <fh_session>]` and streams events back |
| `session/cancel` | Works as a notification (no id) or a request (with id); acknowledges the pending prompt with `stopReason: cancelled` within 3 s and kills the process tree asynchronously |
| `session/close` | Cancels any in-flight prompt and removes the session mapping |
| `session/set_model` / `session/set_mode` | Legacy client compatibility |

`session/prompt` accepts a string or an ACP content-block array; one message is limited to 200000 characters. Prompts over 12000 characters are written to a temp file and handed to `freehand -p -` on stdin, so they are not bound by the Windows 32767-character command-line limit (temp file removed after the turn).

## Permissions and security

- Supported modes: `read-only` (default), `workspace-write`, `danger-full-access`.
- **FreeHand has no sandbox.** `read-only` only prepends a soft instruction to the prompt ("do not write or modify files, and do not run commands with side effects"); it cannot technically prevent the model from using its shell or writing files. Do not treat it as a hard sandbox.
- **Credential forwarding is scoped to your config.** The bridge forwards only the environment variables your active FreeHand configuration uses: the provider's default `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` when no explicit key variable is named, or the names in `api_key_env` / `gateway.api_key_env`. Credentials saved in `auth.json` are read by FreeHand directly. Other environment variables are not passed unless `FREEHAND_BRIDGE_PASS_PROVIDER_KEYS=1`. `FREEHAND_BRIDGE_MODELS_KEY` is used only for the bridge's own model-list request and is never logged.
- The bridge never logs prompt text by default; with `FREEHAND_BRIDGE_DEBUG=1` it logs lengths, model, event types and redacted 300-character snippets only.
- The bridge only forwards FreeHand's capabilities and is not responsible for actions FreeHand performs.

## Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| `session/new timed out` / `session/load timed out` | Older versions wrote Chinese text to a non-UTF-8 stdout and failed to answer; v7+ uses UTF-8 byte-level stdio. If it still happens, check `bridge-debug.log` and make sure the bridge data directory is writable |
| Long waits, or `stalled: no activity` | The upstream model is retrying (quota or rate limit). Progress is streamed as thought chunks so the client no longer goes silent for 10 minutes; check `[retry]` hints or your provider's quota |
| Empty model list / only the current model | The picker always shows the current model. Check `api_base` / `api_key_env` in `config.json`; if your endpoint has no `GET /v1/models`, set `FREEHAND_BRIDGE_MODELS=model-a,model-b`. See `MODELS_HTTP` / `MODELS_FAIL` in `bridge-debug.log` |
| Reply ends with `FreeHand 未完成：error` | The model or endpoint returned an error. Usually quota or an unavailable model; check your provider, switch models or wait for the quota to reset |
| Model switch has no effect | Only valid model values are accepted; invalid values are ignored. Look for `SET_MODEL` in `bridge-debug.log` |
| Old conversation context is gone | The bridge data directory changed or FreeHand pruned the session; a new FreeHand session is started automatically and the bridge tells you |
| Manual bridge check | Run the tests below, or pipe ACP JSON-RPC lines into `bridge.py` directly |

For deeper debugging, set `FREEHAND_BRIDGE_DEBUG=1`, restart DS Bot, and read `bridge-home\bridge-debug.log`.

## Testing

```powershell
python -m unittest discover -s tests -v
```

The tests are offline: they start a mock OpenAI-compatible model endpoint on a random local port (serving both Chat Completions and Responses formats) and drive the bridge over ACP exactly like DS Bot, without calling a real model or spending credits. `tests/test_generic.py` covers the non-ACP entrypoints (the `ask` CLI and the `mcp` server) against the bundled fake CLI. The bridge tests use a locally installed FreeHand when present and otherwise fall back to a small bundled fake CLI (`tests/fake_freehand.py`, set `FREEHAND_TEST_FAKE=1` to force it), so the whole suite runs on any machine and on CI.

Continuous integration: this repository runs syntax checks and the full offline test suite (helper tests, bridge tests and the generic CLI/MCP tests) on GitHub Actions via [`.github/workflows/ci.yml`](.github/workflows/ci.yml); the same file is kept as [`examples/github-actions-ci.yml`](examples/github-actions-ci.yml) so forks or other ACP projects can copy it (pushing workflow files requires a token with the `workflow` scope).

## Known limitations

- Images: user-attached images are accepted in ACP mode (up to 8 per message, 16 MB each) and handed to FreeHand, which views them through its own transcript mechanism; MCP mode takes text tasks only. No ACP-side MCP server, terminal or filesystem extensions (the separate `bridge.py mcp` mode is a small MCP server with `freehand_run` / `freehand_list_models` only).
- Relies on FreeHand's `--json` event stream; if FreeHand changes the event shape, the parser may need an update.
- Each user message starts one `freehand -p` process (continuations use `--resume`); cold start is about 1–3 seconds.
- Live model discovery uses OpenAI-style `GET /v1/models`; providers with other auth schemes (for example Anthropic) rely on FreeHand's saved/cached list or `FREEHAND_BRIDGE_MODELS`.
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
CHANGELOG.md            release notes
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
