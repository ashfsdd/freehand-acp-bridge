# Security policy

## Reporting a vulnerability

Please **do not** report security problems in public issues, discussions or pull requests.

Use GitHub's private vulnerability reporting instead: open the repository's **Security** tab and choose **Report a vulnerability** (direct link: <https://github.com/ashfsdd/freehand-acp-bridge/security/advisories/new>).

Include:

- the bridge version (`bridge.py` `__version__` or commit hash) and your Windows / Python / FreeHand versions;
- steps to reproduce and the impact;
- any suggested fix, if you have one.

Redact API keys, tokens, personal paths and private prompt content from logs and screenshots before sending anything.

## Scope notes

- The bridge runs the FreeHand CLI locally and forwards model output to it. **FreeHand has no sandbox**; the `read-only` mode is a soft instruction in the prompt, not a hard security boundary. See "Permissions and security" in the README.
- The bridge passes only the configured gateway key to the FreeHand child process by default. Other provider keys are not forwarded unless `FREEHAND_BRIDGE_PASS_PROVIDER_KEYS=1` is set.
- Never paste real credentials, `auth.json`, `bridge-home`, `config.json` with keys, or full debug logs into public threads.
