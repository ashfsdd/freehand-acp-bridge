# freehand-acp-bridge

[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml)
[![Platform: Windows](https://img.shields.io/badge/platform-Windows%2010%2F11-0078D4.svg)](#环境要求)
[![Latest release](https://img.shields.io/github/v/release/ashfsdd/freehand-acp-bridge?color=6f42c1)](https://github.com/ashfsdd/freehand-acp-bridge/releases)

**一个 ACP（Agent Client Protocol，智能体客户端协议）stdio 桥接程序：让 DS Bot 和其它 ACP 客户端在原生 Windows 上直接使用 FreeHand CLI，不需要 WSL。**

许可证：MIT · 平台：Windows · Python：3.10+ · 依赖：无（仅标准库）

> 如果觉得项目好用，欢迎点个 Star；也欢迎提交 Issues 和 PR，一起把这个开源项目做得更好。

English documentation: [README.md](README.md)

![工作原理：DS Bot 等 ACP 客户端通过 stdio 连接 bridge.py；bridge.py 每轮调用一次原生 Windows 上的 FreeHand CLI；FreeHand 请求 Magpie 网关，同时桥接从网关读取实时模型列表。](docs/assets/architecture.svg)

## 为什么需要它

FreeHand 自带 `freehand acp`，但它依赖 Unix socket，在原生 Windows 上不可用（只能在 WSL2 里跑）。本桥改用 FreeHand 的无头模式（`freehand -p --json`），把它逐行输出的 JSON 事件转换成 ACP 的 `session/update` 通知，这样 Windows 上的 ACP 客户端（例如 DSH 桌面端里的 DS Bot）就能直接驱动 FreeHand。

本桥不包含 FreeHand 或 DS Bot，也不代理模型 API，只负责在两者之间通过 stdio 做协议转换。

## 特性

- **ACP v1 over stdio**：`initialize`、`authenticate`、`session/new`、`session/load`、`session/set_config_option`、`session/prompt`、`session/cancel`、`session/close`，并兼容旧版 `session/set_model` / `session/set_mode`。
- **流式进度**：模型调用、重试和工具活动都以 `agent_thought_chunk` 发送；回复正文只保留真正的回答。
- **模型列表动态同步**：读取 Magpie 网关的 `/v1/models`（60 秒缓存），展示路由组 `group/*` 与自动路由 `auto/*`，并按价格数据标注「免费 / 按量」。在 Magpie 里新增模型不需要改代码。
- **模型切换**：选中的模型保存到桥接的 `config.json`，并通过 `--model` 传给 FreeHand；新会话默认沿用。
- **会话持久化**：ACP 会话与 FreeHand 会话的对应关系保存在 `bridge-sessions.json`，桥接重启后仍可恢复同一个 FreeHand 对话。
- **隔离数据目录**：独立的 `bridge-home` 让桥接不与 FreeHand 桌面端共用配置、会话和锁文件。
- **健壮**：UTF-8 字节级 stdio（即使父进程给 Python 的是非 UTF-8 管道也能工作）、原子写配置、取消 3 秒内应答、同会话并发保护、超时看门狗、日志脱敏与轮转，以及对模型、模式、会话 id 的严格校验。
- **可移植**：路径自动探测或用环境变量配置；不写死任何用户相关的路径。

## 环境要求

- Windows 10/11（在 Windows 11 上开发和测试；其它平台理论可跑但未测试）
- Python 3.10+（用 3.12 测试）
- 已安装 FreeHand CLI（`freehand.exe`）
- 一个 ACP 客户端：DS Bot（DSH 桌面端的本地 Agent 能力）或任何支持 ACP over stdio 的客户端
- 可选：Magpie 本地网关，提供 `/v1/models` 和模型路由。没有它时，桥接回退到本地的 `models.json` 快照，或只显示当前模型。

已验证环境：Windows 11 上的 FreeHand 0.1.6 和 0.2.0、DS Bot 0.4.15、Python 3.12。

## 快速开始

1. 克隆或复制本仓库到任意目录，例如 `C:\Tools\freehand-acp-bridge`。
2. 在该目录打开 PowerShell 并运行：

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install.ps1
   ```

   脚本会找到 `freehand.exe`、创建桥接数据目录、生成最小 `config.json` 与 `auth.json`，并打印后续步骤。若想自动把 Agent 注册进 DS Bot（需先关闭 DSH / DS Bot；加 `-Force` 可跳过运行中检查）：

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install.ps1 -RegisterDsBot
   ```

3. 也可以手动注册：在 DS Bot 的自定义本地 Agent 里添加一项（`%USERPROFILE%\.dsh\bot\state.json` → `localAgents.custom`，或 DS Bot 界面）。示例见 [`examples/ds-bot-local-agent.json`](examples/ds-bot-local-agent.json)：

   ```
   command: C:\Path\To\Python\python.exe
   args:    ["C:\Tools\freehand-acp-bridge\bridge.py"]
   env:     FREEHAND_BIN=<freehand.exe 完整路径>
            FREEHAND_BRIDGE_HOME=<桥接数据目录，可选>
   ```

4. 在 DS Bot 里发起对话。模型下拉列表由网关提供，选一个模型发消息即可。

## 模型接入流程（低耦合）

```
模型服务商 API ──▶ Magpie（添加 provider / 模型 / 路由组）──▶ GET /v1/models
                                                              │
                                                              ▼
               FreeHand  ── freehand --json -p <prompt> --model <选中的值> ──▶ 该网关
```

- 以后要加模型或换模型：只在 **Magpie** 里配置。只要模型以 `group/*` 或 `auto/*` 出现在 `/v1/models` 里，它就会在 60 秒缓存后（或重开会话后）出现在 DS Bot 的模型下拉框里，不需要修改桥接代码。
- 网关地址取自桥接 `config.json` 里的 `api_base`（默认 `http://127.0.0.1:3425/v1`），也可用环境变量 `FREEHAND_BRIDGE_GATEWAY_BASE`。为保证安全，明文 `http://` 只允许本机回环地址，其它主机必须使用 `https://`。
- 其它渠道的非 `group/*`、非 `auto/*` 模型不会显示在下拉框里（保持列表简洁），调试时仍可用 `session/set_model` 指定。

## 环境变量

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `FREEHAND_BIN` | 自动探测 | `freehand.exe` 完整路径。探测顺序：本变量 → 同级 `..\FreeHand\.venv\Scripts\freehand.exe` → `PATH` → 用户目录 |
| `FREEHAND_BRIDGE_HOME` | 自动推导 | 桥接数据目录。未设置时：若系统 `FREEHAND_HOME` 存在且不是 `~/.freehand`，使用它同级的 `bridge-home`；否则 `~/.freehand-acp-bridge` |
| `FREEHAND_BRIDGE_ENV_FILE` | `~/.dsh/.env` | 可选的 `.env` 文件，用于读取 `MAGPIE_GATEWAY_KEY` |
| `FREEHAND_BRIDGE_GATEWAY_BASE` | `http://127.0.0.1:3425/v1` | 仅当 `config.json` 没有 `api_base` 时兜底 |
| `FREEHAND_BRIDGE_TIMEOUT` | `600` | 单轮沉默超过该秒数后终止本轮并杀掉整棵进程树 |
| `FREEHAND_BRIDGE_DEBUG` | 关闭 | 设为 `1/true/yes/on` 时写 `bridge-debug.log`（已脱敏，5 MB 轮转） |
| `FREEHAND_BRIDGE_DEFAULT_MODEL` | `group/free-first` | 初始 / 兜底模型 |
| `FREEHAND_BRIDGE_PASS_PROVIDER_KEYS` | 关闭 | 设为 `1/true/yes/on` 时额外把 `OPENAI_API_KEY`、`ANTHROPIC_API_KEY`、`MAGPIE_API_BASE` 传给 FreeHand |

> 注意：系统级 `FREEHAND_HOME` 指向 FreeHand 桌面端的数据目录，桥接**故意不直接使用它**，因此不会与桌面端共用配置、会话或锁文件。

## 桥接数据目录（`bridge-home`）

| 文件 | 用途 |
| --- | --- |
| `config.json` | 桥接侧的 FreeHand 配置（`api_base`、`model`、`gateway` 等）；切换模型会更新 `model` |
| `auth.json` | 网关密钥（`api_keys.MAGPIE_GATEWAY_KEY`） |
| `models.json` | 模型列表回退缓存；每次从网关成功拉取后会合并刷新，保留其它渠道条目 |
| `bridge-sessions.json` | ACP 会话到 FreeHand 会话、模型、模式和工作目录的映射（保留最近 300 条） |
| `bridge-debug.log` | 仅在开启 `FREEHAND_BRIDGE_DEBUG` 时写入；不记录提示词原文，密钥已脱敏 |

最小 `config.json` 示例见 [`examples/config.example.json`](examples/config.example.json)。

## 已实现的 ACP 方法

| 方法 | 说明 |
| --- | --- |
| `initialize` | 返回协议版本、`loadSession: true`、`sessionCapabilities.load/close`、`promptCapabilities.image=false` |
| `authenticate` | 空实现（认证交给 FreeHand 自身配置） |
| `session/new` | 新建会话，返回 `mode` 与 `model` 两个 `configOptions` |
| `session/load` | 恢复会话（从 `bridge-sessions.json` 恢复模型、模式和 FreeHand 会话 id） |
| `session/set_config_option` | `configId="mode"` 或 `"model"`；非法值忽略并回落到安全默认 |
| `session/prompt` | 调用 `freehand --json -p <prompt> --model <model> [--resume <fh_session>]`，流式回传事件 |
| `session/cancel` | 通知（无 id）或请求（带 id）均可；3 秒内回原 prompt `stopReason: cancelled`，并异步杀掉进程树 |
| `session/close` | 取消在途请求并删除会话映射 |
| `session/set_model` / `session/set_mode` | 兼容旧客户端 |

`session/prompt` 的 `prompt` 接受字符串或 ACP 内容块数组；单条消息最多 16000 字符（Windows 命令行长度限制）。

## 权限与安全

- 支持三种模式：`read-only`（默认）、`workspace-write`、`danger-full-access`。
- **FreeHand 本身没有沙箱。** `read-only` 只是在提示词前加一段软提示（「不要写入或修改文件，不要运行有副作用的命令」），技术上无法阻止模型调用 shell 或写文件。不要把它当成硬隔离。
- 桥接会把网关密钥（`MAGPIE_GATEWAY_KEY`）传给 FreeHand 子进程；其它服务商密钥（`OPENAI_API_KEY`、`ANTHROPIC_API_KEY`、`MAGPIE_API_BASE`）**默认不传**，除非设置了 `FREEHAND_BRIDGE_PASS_PROVIDER_KEYS=1`。
- 桥接默认不记录提示词原文；仅在 `FREEHAND_BRIDGE_DEBUG=1` 时记录长度、模型、事件类型以及脱敏后的 300 字符片段。
- 本桥只转发 FreeHand 的能力，不对 FreeHand 执行的操作负责。

## 故障排查

| 现象 | 原因与处理 |
| --- | --- |
| `session/new timed out` / `session/load timed out` | 旧版向非 UTF-8 的 stdout 写中文会报错导致无响应；v7 已改为 UTF-8 字节级 stdio。若仍出现，看 `bridge-debug.log`，并确认桥接数据目录可写 |
| 等很久才回，或报 `stalled: no activity` | 上游模型在重试（配额或限流）。现在进度会以思考块持续回传，客户端不会再静默 10 分钟；可看 `[retry]` 提示或 Magpie 的额度 |
| 模型列表为空 / 一直停在「正在读取模型」 | 确认 Magpie 网关在 `http://127.0.0.1:3425` 运行、`auth.json` 里的 key 正确；网关不可达时桥接回退到缓存的 `models.json` |
| 回复结尾出现 `FreeHand 未完成：error` | 模型或网关返回错误，通常是额度不足或模型不可用；换模型或等额度刷新 |
| 切换模型没生效 | 只接受下拉框里的值，非法值会被忽略。可在 `bridge-debug.log` 里看 `SET_MODEL` |
| 旧对话上下文丢了 | 桥接数据目录变了，或 FreeHand 清理了该会话；桥接会自动开启新会话并提示 |
| 想手动检查桥接 | 运行下方测试，或直接把 ACP JSON-RPC 行管道输入 `bridge.py` |

更深入的调试：设置 `FREEHAND_BRIDGE_DEBUG=1`，重启 DS Bot，查看 `bridge-home\bridge-debug.log`。

## 测试

```powershell
python -m unittest discover -s tests -v
```

测试是离线的：在随机本地端口启动一个假模型网关，完全按 DS Bot 的 ACP 方式驱动桥接，不调用真实模型、不花额度。需要本机已安装 FreeHand（否则自动跳过）。

持续集成：把 [`examples/github-actions-ci.yml`](examples/github-actions-ci.yml) 复制为 `.github/workflows/ci.yml`，即可在 GitHub Actions 上运行语法检查和测试（推送 workflow 文件需要带 `workflow` 权限的令牌）。

## 已知限制

- 仅支持文本（`promptCapabilities.image=false`）；不提供 MCP server、终端或文件系统等 ACP 扩展能力。
- 依赖 FreeHand 的 `--json` 事件流；如果 FreeHand 改动事件结构，解析器可能需要同步更新。
- 每条用户消息会启动一个 `freehand -p` 进程（续聊走 `--resume`），冷启动约 1–3 秒。
- `read-only` 只是软约束，见上文。

## 目录结构

```
bridge.py               主程序（单文件，纯标准库）
freehand-acp.cmd        可选的命令行包装（py -3 或 FREEHAND_BRIDGE_PYTHON）
install.ps1             Windows 安装 / DS Bot 注册辅助脚本
examples/               配置、DS Bot 本地 Agent 示例与 CI 模板
docs/assets/            两版 README 共用的架构图
tests/                  离线 unittest 测试（桥接 + 辅助函数）
.github/ISSUE_TEMPLATE/ Issue 表单模板与 Discussions 入口
CONTRIBUTING.md         参与贡献指南
SECURITY.md             安全问题私下报告方式
README.md               English documentation (same content)
README.zh-CN.md         中文文档（本文件）
LICENSE                 MIT
```

## 参与贡献

欢迎在 [GitHub Discussions](https://github.com/ashfsdd/freehand-acp-bridge/discussions) 提问或分享你的客户端配置，也欢迎提交 Issue 和 Pull Request！

- **问题与讨论**：在 Discussions 里说明你用的客户端、桥接配置和已经试过的步骤。
- **Issue**：请附上操作系统版本、Python 版本、FreeHand 版本、DS Bot 版本、桥接版本以及复现步骤。桥接问题请设置 `FREEHAND_BRIDGE_DEBUG=1`，并附上 `bridge-debug.log` 里相关的（已脱敏）日志；更多说明见 [`CONTRIBUTING.md`](CONTRIBUTING.md)。
- **Pull Request**：先 fork 仓库、建一个主题分支，运行 `python -m unittest discover -s tests -v`，并说明改了什么、怎么验证。保持 `bridge.py` 为单文件、无第三方依赖。如果行为有变化，请同时更新 `README.md` 和 `README.zh-CN.md`，保持两者一致。
- **请勿提交**密钥、令牌、个人路径、`bridge-home`、日志或本机状态文件。
- 提交贡献即表示你同意以 MIT 许可证授权你的贡献。

如果觉得项目好用，欢迎点个 Star；也欢迎提交 Issues 和 PR，一起把这个开源项目做得更好。

## 许可证

[MIT](LICENSE)
