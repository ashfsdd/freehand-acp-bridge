# Changelog

## 7.3.0 — 2026-12-31

### Added

- The bridge is now reusable from agents beyond DS Bot / DSH through two extra entrypoints that
  share the same FreeHand plumbing, model resolution, data directory and timeouts:
  - `bridge.py mcp` — an MCP server over stdio with tools `freehand_run` (task, optional cwd,
    model, session_id) and `freehand_list_models`. Replies include `structuredContent.session_id`
    so the next call can continue the same FreeHand conversation.
  - `bridge.py ask "<task>"` — a one-shot CLI for any agent that can run shell commands
    (`--cwd`, `--model`, `--session`, `--timeout`, `--json`, `--list-models`; `ask -` reads the
    task from stdin).
- `examples/mcp-server.json` sample MCP client config.
- `tests/test_generic.py`: offline tests for the `ask` CLI and the `mcp` server (3 tests); CI runs them.

### Fixed

- A stale `FREEHAND_BASH` (for example after a WorkBuddy or Git upgrade moved `bash.exe`) no longer
  makes FreeHand exit with "no bash was found": the bridge now verifies that path and falls back to
  a real `bash.exe` on the machine (PATH, Git for Windows, WorkBuddy's bundled PortableGit) before
  starting FreeHand. Helper tests: 12.

### Changed

- README (both languages) documents the three entrypoints and no longer frames the bridge as DS Bot-only.
- Default mode is unchanged: running `python bridge.py` with no arguments still speaks ACP over stdio.

## 7.2.2 — 2026-12-30

### Fixed

- Long messages no longer bounce with `消息太长（超过 16000 字符）`. The per-message limit is raised to
  200000 characters; prompts over 12000 characters are written to a temp UTF-8 file and read by
  `freehand -p -` from stdin, avoiding the Windows 32767-character command-line limit. The temp file is
  removed after the turn.
- 11 bridge tests (new `test_long_prompt_via_stdin`, skipped against a real FreeHand like the image test).

## 7.2.1 — 2026-12-29

### Fixed

- Permission modes now use the ACP mode ids DS Bot maps its presets to: `read-only`, `accept-edits`
  (workspace write) and `bypass` (full access). Previously the bridge advertised `workspace-write` /
  `danger-full-access`, which DS Bot did not recognise, so its "workspace write" choice was never
  sent and FreeHand stayed in read-only mode.
- Image viewing now works in read-only mode too: the read-only reminder and attachment note state
  that editing this session's own `transcript.json` to view an attached image is allowed (it is how
  FreeHand's system prompt views local images); previously the read-only instruction made the model
  refuse that step and report that it could not see the image.
- 10 bridge tests: added a test for the DS Bot permission-mode ids.

## 7.2.0 — 2026-12-29

### Added

- Image input: the bridge now advertises `promptCapabilities.image=true` and accepts ACP image content
  blocks in `session/prompt` (PNG/JPEG/GIF/WEBP, up to 8 images per message, 16 MB each). Each image is
  saved to a shared temp file and listed in a short note prepended to the FreeHand prompt; FreeHand's
  own system prompt already teaches the model to view a local image by adding it to `transcript.json`,
  so the model opens the attachment first and then answers. Works with FreeHand's headless `-p` mode
  on native Windows, where `freehand acp` is not available.
- Offline tests now cover the image capability and forwarding path (9 bridge tests in total).

## 7.1.2 — 2026-12-28

### Fixed

- A config-file `acp_bridge.model_filter` no longer hides models passed explicitly through
  `FREEHAND_BRIDGE_MODELS`. The explicit list is already a hand-picked allow-list and is now used
  verbatim; only the `FREEHAND_BRIDGE_MODEL_FILTER` environment variable still filters it (and that
  variable continues to override the config setting for every model source).

### Tests and CI

- Added `tests/fake_freehand.py`, a small fake FreeHand CLI used automatically when no real
  FreeHand is installed (`FREEHAND_TEST_FAKE=1` forces it). The 8 bridge tests now really run on
  GitHub Actions instead of being skipped, so the workflow covers the full offline suite.
- The mock gateway in the tests no longer prints a traceback when a cancelled request drops its
  connection.

## 7.1.1 — 2026-12-28

- Added a per-install model-list filter in `config.json`: `"acp_bridge": {"model_filter": "<regex>"}`.
  The existing `FREEHAND_BRIDGE_MODEL_FILTER` environment variable still works and takes precedence.
  This lets a client shorten the model picker without changing the client's environment or editing code.

## 7.1.0 — 2026-12-27

Provider-agnostic model handling and setup. No preferred model service or extra gateway is required.

### Changed

- The model picker no longer filters for any vendor-specific prefix. It reads, in order:
  `FREEHAND_BRIDGE_MODELS`, the active FreeHand connection's saved model list, an optional
  OpenAI-compatible `GET <api_base>/models`, FreeHand's cached `models.json`, and the current model.
- The hard-coded default model was removed. If no model is configured, the bridge omits `--model`
  and lets FreeHand use its own default.
- `install.ps1` now copies your existing FreeHand `config.json`, `auth.json` and `models.json` into
  the isolated `bridge-home` (only missing files). It no longer writes a provider-specific config
  or placeholder key, and stops with instructions if FreeHand is not configured yet.
- `save_current_model` updates the active connection generically (any connection name), not just
  one vendor's connection key.
- The bridge forwards only the credential environment variables referenced by the active FreeHand
  config (`api_key_env`, `gateway.api_key_env`, or the provider default `OPENAI_API_KEY` /
  `ANTHROPIC_API_KEY`). `FREEHAND_BRIDGE_PASS_PROVIDER_KEYS=1` still forces both common keys.
- Live model-list results are cached in `bridge-models.json`; FreeHand's own `models.json` is no
  longer rewritten.
- `FREEHAND_BRIDGE_ENV_FILE` has no implicit `.dsh/.env` default; set it explicitly if you want
  credentials loaded from a file.
- New optional variables: `FREEHAND_BRIDGE_MODELS`, `FREEHAND_BRIDGE_MODELS_BASE`,
  `FREEHAND_BRIDGE_MODELS_KEY`, `FREEHAND_BRIDGE_MODEL_FILTER`. The old
  `FREEHAND_BRIDGE_GATEWAY_BASE` name is still accepted as an alias.
- Model-id validation now accepts common provider formats such as `@scope/model`, `org/model` and
  `llama3:8b` (still rejects values starting with `-`).
- Documentation, diagrams, examples and tests were updated; the tests use a generic
  OpenAI-compatible mock endpoint in both Chat Completions and Responses formats.

## 7.0.0 — 2026-12-27

- Initial public release: ACP v1 stdio bridge for the native Windows FreeHand CLI, live model
  picker, resumable sessions, cancel handling, isolated data directory, offline test suite.
