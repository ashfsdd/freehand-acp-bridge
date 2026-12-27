# Contributing

Thanks for helping make **freehand-acp-bridge** better. Questions, setup reports and pull requests are welcome. 欢迎参与，中文要点见文末。

## Ways to help

- **Share a setup**: tell us which ACP client you use (DS Bot, Zed, JetBrains, ...) and what worked or was confusing in [Discussions](https://github.com/ashfsdd/freehand-acp-bridge/discussions).
- **Improve the docs**: fixes in `README.md` and `README.zh-CN.md` are valuable, as long as both stay in sync.
- **Fix a bug or add a focused feature**: include a test when behavior changes.

## Ground rules

- `bridge.py` stays a **single file** using only the **Python standard library** (Python 3.10+); Windows is the primary target.
- Keep pull requests focused on one change and describe what changed and how you verified it.
- Run the offline test suite before opening a pull request:

  ```powershell
  python -m unittest discover -s tests -v
  ```

  The suite starts a mock model gateway on a random local port and never calls a real model. A local FreeHand install is needed for the bridge tests; helper tests run without it.
- Never commit API keys, tokens, personal paths, `bridge-home`, logs or local state files. Use generic paths such as `C:\Path\To\...` in examples and docs.
- Update both `README.md` and `README.zh-CN.md` when behavior, options or installation steps change.
- By contributing, you agree that your contributions are licensed under the MIT License.

## Pull requests

1. Fork the repository and create a topic branch from `main`.
2. Make the change, run the tests, and keep the diff small and readable.
3. In the pull request description, explain the problem, the approach and the verification you ran.
4. Be kind and assume good faith in reviews and discussions.

## 中文要点

- 欢迎在 [Discussions](https://github.com/ashfsdd/freehand-acp-bridge/discussions) 提问或分享你的客户端配置，也欢迎提交 Issue 和 PR。
- `bridge.py` 保持**单文件**、只用 **Python 标准库**（Python 3.10+），主要面向 Windows。
- 行为改动请附测试；提交前运行 `python -m unittest discover -s tests -v`（离线、不调用真实模型、不产生费用）。
- 请勿提交密钥、令牌、个人路径、`bridge-home`、日志或本机状态文件；示例路径用 `C:\Path\To\...`。
- 文档改动请同步更新 `README.md` 和 `README.zh-CN.md`；贡献默认按 MIT 许可证授权。
