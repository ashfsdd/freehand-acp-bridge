# freehand-acp-bridge

[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml)
[![Platform: Windows](https://img.shields.io/badge/platform-Windows%2010%2F11-0078D4.svg)](#环境要求)
[![Latest release](https://img.shields.io/github/v/release/ashfsdd/freehand-acp-bridge?color=6f42c1)](https://github.com/ashfsdd/freehand-acp-bridge/releases)
[![CI](https://github.com/ashfsdd/freehand-acp-bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/ashfsdd/freehand-acp-bridge/actions/workflows/ci.yml)

**一个可在 Windows 上给任何 Agent 复用的 FreeHand 适配器：支持 ACP stdio（DS Bot、DSH、Zed 等）、MCP 服务器和单次命令三种入口，驱动原生 Windows 上的 FreeHand CLI，不需要 WSL。**

许可证：MIT · 平台：Windows · Python：3.10+ · 依赖：无（仅标准库）

> 如果觉得项目好用，欢迎点个 Star；也欢迎提交 Issues 和 PR，一起把这个开源项目做得更好。

English documentation: [README.md](README.md)

![工作原理：DS Bot 等 ACP 客户端通过 stdio 连接 bridge.py；bridge.py 每轮调用一次原生 Windows 上的 FreeHand CLI；FreeHand 使用你自己配置的服务商或端点，桥接还可选地从该 OpenAI 兼容端点读取模型列表。](docs/assets/architecture.svg)

## 为什么需要它

FreeHand 自带 `freehand acp`，但它依赖 Unix socket，在原生 Windows 上不可用（只能在 WSL2 里跑）。本桥改用 FreeHand 的无头模式（`freehand -p --json`），把它逐行输出的 JSON 事件转换成 ACP 的 `session/update` 通知，这样 Windows 上的 ACP 客户端（例如 DSH 桌面端里的 DS Bot）就能直接驱动 FreeHand。

本桥不包含 FreeHand 或 DS Bot，不代理或转售模型 API，也**不偏好任何模型服务商**。你在 FreeHand 里已经配好的账号、API Key 或端点，桥接直接沿用。

## 特性

- **ACP v1 over stdio**：`initialize`、`authenticate`、`session/new`、`session/load`、`session/set_config_option`、`session/prompt`、`session/cancel`、`session/close`，并兼容旧版 `session/set_model` / `session/set_mode`。
- **三种入口，同一套 FreeHand 管道**：除默认的 ACP Agent 外，还可运行 `python bridge.py mcp` 作为 MCP stdio 服务器（工具 `freehand_run`、`freehand_list_models`），或 `python bridge.py ask "<任务>"` 做单次调用（支持 `--cwd`、`--model`、`--session`、`--json`、`--list-models`）。桥接不依赖 DS Bot。
- **沿用你现有的 FreeHand 配置**：支持 FreeHand 账号登录、OpenAI / Anthropic 的 API Key，或任意 OpenAI 兼容端点（本地或远程）。安装脚本会把现有的 FreeHand 配置与凭据复制到桥接的独立数据目录，不需要另外注册账号或额外接入网关。
- **模型下拉框不绑定服务商**：模型来源依次可以是 `FREEHAND_BRIDGE_MODELS` 显式列表、当前 FreeHand 连接保存的模型列表、可选的 OpenAI 风格 `GET <api_base>/models`、FreeHand 缓存的模型列表，以及配置里的当前模型。这些都不是必需的：没有任何列表时下拉框仍会显示当前模型；连当前模型也没有时，桥接不传 `--model`，交给 FreeHand 用自己的默认值。
- **模型切换**：选中的模型保存到桥接的 `config.json`（顶层 `model` 以及当前连接的 `model`），并通过 `--model` 传给 FreeHand；新会话默认沿用。
- **流式进度**：模型调用、重试和工具活动都以 `agent_thought_chunk` 发送；回复正文只保留真正的回答。
- **会话持久化**：ACP 会话与 FreeHand 会话的对应关系保存在 `bridge-sessions.json`，桥接重启后仍可恢复同一个 FreeHand 对话。
- **隔离数据目录**：独立的 `bridge-home` 让桥接不与 FreeHand 桌面端共用配置、会话和锁文件。
- **健壮**：UTF-8 字节级 stdio（即使父进程给 Python 的是非 UTF-8 管道也能工作）、原子写配置、取消 3 秒内应答、同会话并发保护、超时看门狗、日志脱敏与轮转，以及对模型、模式、会话 id 的严格校验。
- **可移植**：路径自动探测或用环境变量配置；不写死任何用户相关的路径。

## 环境要求

- Windows 10/11（在 Windows 11 上开发和测试；其它平台理论可跑但未测试）
- Python 3.10+（用 3.12 测试）
- 已安装 FreeHand CLI（`freehand.exe`），并且已经按你平时的方式配好模型接入：`freehand login`（ChatGPT 账号）、`freehand login openai` / `freehand login anthropic`、`freehand login --key-env NAME`，或在 FreeHand 里配置任意 OpenAI 兼容端点
- 任意支持 ACP over stdio 的客户端（DSH 桌面端里的 DS Bot、DSH、Zed 等），或 MCP 客户端（`python bridge.py mcp`），或能运行命令行即可（`python bridge.py ask`）
- 可选：如果你的端点是 OpenAI 兼容的并提供 `GET /v1/models`，桥接可以从中读取模型列表；没有它时，用 FreeHand 保存/缓存的列表或设置 `FREEHAND_BRIDGE_MODELS` 即可

已验证环境：Windows 11 上的 FreeHand 0.1.6 和 0.2.0、DS Bot 0.4.15、Python 3.12。

## 快速开始

1. 先在终端确认 FreeHand 自己能正常工作（`freehand --version`）。如果还没配置过，先运行 `freehand login`，或在 FreeHand 里配置好服务商 / 端点。
2. 克隆或复制本仓库到任意目录，例如 `C:\Tools\freehand-acp-bridge`。
3. 在该目录打开 PowerShell 并运行：

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install.ps1
   ```

   脚本会找到 `freehand.exe`、创建独立的桥接数据目录，并把现有的 FreeHand `config.json`、`auth.json`、`models.json` 复制进去（只复制缺失的文件，已有的桥接设置不会被覆盖），然后打印后续步骤。服务商、账号和密钥都保持原样。如果 FreeHand 还没配置过，脚本会说明先怎么配置并停止。若想自动把 Agent 注册进 DS Bot（需先关闭 DSH / DS Bot；加 `-Force` 可跳过运行中检查）：

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install.ps1 -RegisterDsBot
   ```

4. 也可以手动注册：在 DS Bot 的自定义本地 Agent 里添加一项（`%USERPROFILE%\.dsh\bot\state.json` → `localAgents.custom`，或 DS Bot 界面）。示例见 [`examples/ds-bot-local-agent.json`](examples/ds-bot-local-agent.json)：

   ```
   command: C:\Path\To\Python\python.exe
   args:    ["C:\Tools\freehand-acp-bridge\bridge.py"]
   env:     FREEHAND_BIN=<freehand.exe 完整路径>
            FREEHAND_BRIDGE_HOME=<桥接数据目录，可选>
   ```

5. 在 DS Bot 里发起对话。模型下拉框使用你 FreeHand 配置里的模型；选一个（或保留默认）发消息即可。

## 给其他 Agent 使用（ACP / MCP / CLI）

桥接不依赖 DS Bot，按你的 Agent 选入口即可：

| 你的 Agent | 接法 | 模式 |
| --- | --- | --- |
| 任意 ACP 客户端（DS Bot、DSH、Zed 等） | 运行 `python bridge.py`（默认，ACP over stdio） | ACP v1 |
| 任意 MCP 客户端（Claude Code、Codex、Cursor 等） | 把 `python bridge.py mcp` 注册为 stdio MCP 服务器；工具：`freehand_run`、`freehand_list_models` | MCP stdio |
| 能运行命令行即可 | `python bridge.py ask "<任务>" [--cwd DIR] [--model M] [--session ID] [--json]` | 单次 CLI |

MCP 示例见 [`examples/mcp-server.json`](examples/mcp-server.json)：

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

命令行示例：

```powershell
python bridge.py ask "用一句话总结 README.md" --cwd D:\work
python bridge.py ask "继续刚才的任务" --session 20261230-023746-3a4eed
python bridge.py ask --list-models
```

`freehand_run` 会返回回复正文和 `structuredContent.session_id`；下次调用把它作为 `session_id` 传回即可继续同一个 FreeHand 对话。MCP 和 CLI 模式与 ACP 模式共用同一套模型解析、桥接数据目录（`FREEHAND_BRIDGE_HOME`）、超时和 FreeHand 可执行文件探测。MCP 模式目前只收文本任务（不支持图片块）；ACP 模式支持图片。

## 模型接入流程（不绑定服务商）

```
FreeHand 配置（bridge-home/config.json）            可选 GET <api_base>/models
  model、provider、api_key_env、端点           ◀──   / FREEHAND_BRIDGE_MODELS
                 │
                 ▼
   bridge.py 模型列表（60 秒缓存，无服务商专用逻辑）
   1. FREEHAND_BRIDGE_MODELS（显式列表）
   2. 当前 FreeHand 连接保存的模型列表
   3. OpenAI 兼容的 GET <api_base>/models
   4. FreeHand 缓存的 models.json
   5. config.json 里的当前模型
                 │  --model <选中的值>  （未知模型时不传，交给 FreeHand 默认）
                 ▼
   freehand --json -p <prompt>  →  你自己的服务商 / 端点
```

- 换模型或加模型：在 FreeHand 自己的设置里改，或改 `bridge-home/config.json`；如果服务商不提供模型列表，就设 `FREEHAND_BRIDGE_MODELS=model-a,model-b`。不需要修改桥接代码。
- 实时发现模型是可选的，只使用 OpenAI 兼容的 `GET <base>/models`。地址取自 `config.json` 的 `api_base` 或 `gateway.api_base`（Anthropic 等需要特殊 `/models` 请求头的服务商会跳过）；可用 `FREEHAND_BRIDGE_MODELS_BASE` 覆盖。Bearer 密钥优先用 `FREEHAND_BRIDGE_MODELS_KEY`，否则用配置里 `api_key_env` 指向的环境变量或 `auth.json` 里的值。明文 `http://` 只允许本机回环地址，其它主机必须用 `https://`，且不跟随重定向。
- `FREEHAND_BRIDGE_MODEL_FILTER` 是可选的正则表达式，用来缩短很长的模型列表。也可在安装目录的 `config.json` 里写 `"acp_bridge": {"model_filter": "..."}`（环境变量优先级更高，且对所有模型来源生效）；配置文件里的过滤只作用于自动发现/保存的列表，不会过滤显式设置的 `FREEHAND_BRIDGE_MODELS` 清单（该清单原样使用）。选中的值会写回 `config.json`，并通过 `--model` 传给 FreeHand。

## 环境变量

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `FREEHAND_BIN` | 自动探测 | `freehand.exe` 完整路径。探测顺序：本变量 → 同级 `..\FreeHand\.venv\Scripts\freehand.exe` → `PATH` → 用户目录 |
| `FREEHAND_BRIDGE_HOME` | 自动推导 | 桥接数据目录。未设置时：若系统 `FREEHAND_HOME` 存在且不是 `~/.freehand`，使用它同级的 `bridge-home`；否则 `~/.freehand-acp-bridge` |
| `FREEHAND_BRIDGE_ENV_FILE` | 无 | 可选的 `.env` 文件（`KEY=VALUE` 行），提供 FreeHand 配置引用的凭据（例如 `api_key_env`）；适合客户端以干净环境启动桥接的场景 |
| `FREEHAND_BRIDGE_MODELS` | 无 | 以逗号分隔的模型 ID，直接填入下拉框；服务商没有 `/v1/models` 或想保持简短列表时使用 |
| `FREEHAND_BRIDGE_MODELS_BASE` | 取自 `config.json` | 可选的 OpenAI 兼容 `GET <base>/models` 发现地址（旧名 `FREEHAND_BRIDGE_GATEWAY_BASE` 仍兼容） |
| `FREEHAND_BRIDGE_MODELS_KEY` | 取自 `config.json` | 模型发现请求的 Bearer 密钥；默认使用配置里 `api_key_env` 指向的环境变量或 `auth.json` 条目 |
| `FREEHAND_BRIDGE_MODEL_FILTER` | 取自 `config.json`（`acp_bridge.model_filter`） | 可选正则；只有匹配的模型 ID 或名称才出现在下拉框；此环境变量优先级高于配置文件，并且也会过滤 `FREEHAND_BRIDGE_MODELS`（配置文件里的值不会） |
| `FREEHAND_BRIDGE_DEFAULT_MODEL` | 无 | `config.json` 没有 `model` 时的兜底模型 |
| `FREEHAND_BRIDGE_TIMEOUT` | `600` | 单轮沉默超过该秒数后终止本轮并杀掉整棵进程树 |
| `FREEHAND_BRIDGE_DEBUG` | 关闭 | 设为 `1/true/yes/on` 时写 `bridge-debug.log`（已脱敏，5 MB 轮转） |
| `FREEHAND_BRIDGE_PASS_PROVIDER_KEYS` | 关闭 | 设为 `1/true/yes/on` 时，即使当前配置没用到也把 `OPENAI_API_KEY`、`ANTHROPIC_API_KEY` 传给 FreeHand |

> 注意：系统级 `FREEHAND_HOME` 指向 FreeHand 桌面端的数据目录，桥接**故意不直接使用它**，因此不会与桌面端共用配置、会话或锁文件。

## 桥接数据目录（`bridge-home`）

| 文件 | 用途 |
| --- | --- |
| `config.json` | 桥接使用的 FreeHand 配置（`provider`、`model`、`api_base`、`api_key_env`、`gateway`、`connections` 等），另可设置 `"acp_bridge": {"model_filter": "..."}` 缩短下拉列表；切换模型会更新 `model` 和当前连接的 `model` |
| `auth.json` | FreeHand 凭据：首次安装时从你的 FreeHand 数据目录复制，或在 `FREEHAND_HOME` 指向 `bridge-home` 时用 `freehand login` 保存。没有单独的桥接密钥 |
| `models.json` | FreeHand 缓存的模型列表；仅作为下拉框的回退来源，桥接不会覆盖它 |
| `bridge-models.json` | 最近一次成功请求 `GET /models` 的结果，端点离线时回退使用 |
| `bridge-sessions.json` | ACP 会话到 FreeHand 会话、模型、模式和工作目录的映射（保留最近 300 条） |
| `bridge-debug.log` | 仅在开启 `FREEHAND_BRIDGE_DEBUG` 时写入；不记录提示词原文，密钥已脱敏 |

最小 `config.json` 示例见 [`examples/config.example.json`](examples/config.example.json)。`install.ps1` 会自动复制现有的 FreeHand 配置；示例仅用于自定义场景。要保存密钥，可以在 `FREEHAND_HOME` 指向 `bridge-home` 时运行 `freehand login --key-env MY_API_KEY`，或设置 `MY_API_KEY` 环境变量，或写进 `FREEHAND_BRIDGE_ENV_FILE`。

## 已实现的 ACP 方法

| 方法 | 说明 |
| --- | --- |
| `initialize` | 返回协议版本、`loadSession: true`、`sessionCapabilities.load/close`、`promptCapabilities.image=true` |
| `authenticate` | 空实现（认证交给 FreeHand 自身配置） |
| `session/new` | 新建会话，返回 `mode` 与（已知模型时）`model` 的 `configOptions` |
| `session/load` | 恢复会话（从 `bridge-sessions.json` 恢复模型、模式和 FreeHand 会话 id） |
| `session/set_config_option` | `configId="mode"` 或 `"model"`；非法值忽略并回落到安全默认 |
| `session/prompt` | 调用 `freehand --json -p <prompt> [--model <model>] [--resume <fh_session>]`，流式回传事件 |
| `session/cancel` | 通知（无 id）或请求（带 id）均可；3 秒内回原 prompt `stopReason: cancelled`，并异步杀掉进程树 |
| `session/close` | 取消在途请求并删除会话映射 |
| `session/set_model` / `session/set_mode` | 兼容旧客户端 |

`session/prompt` 的 `prompt` 接受字符串或 ACP 内容块数组；单条消息最多 200000 字符。超过 12000 字符的消息会先写入临时文件，再经 stdin 交给 `freehand -p -`，因此不受 Windows 32767 字符命令行长度限制（该临时文件在一轮结束后删除）。

## 权限与安全

- 支持三种模式：`read-only`（默认）、`workspace-write`、`danger-full-access`。
- **FreeHand 本身没有沙箱。** `read-only` 只是在提示词前加一段软提示（「不要写入或修改文件，不要运行有副作用的命令」），技术上无法阻止模型调用 shell 或写文件。不要把它当成硬隔离。
- **只转发配置用到的凭据。** 桥接传给 FreeHand 子进程的环境变量仅限于当前 FreeHand 配置实际使用的那些：未显式指定密钥变量名时使用服务商默认的 `OPENAI_API_KEY` / `ANTHROPIC_API_KEY`，否则使用 `api_key_env` / `gateway.api_key_env` 指定的变量。保存在 `auth.json` 里的凭据由 FreeHand 自己读取。其它环境变量默认不传，除非设置 `FREEHAND_BRIDGE_PASS_PROVIDER_KEYS=1`。`FREEHAND_BRIDGE_MODELS_KEY` 只用于桥接自己的模型列表请求，不会写入日志。
- 桥接默认不记录提示词原文；仅在 `FREEHAND_BRIDGE_DEBUG=1` 时记录长度、模型、事件类型以及脱敏后的 300 字符片段。
- 本桥只转发 FreeHand 的能力，不对 FreeHand 执行的操作负责。

## 故障排查

| 现象 | 原因与处理 |
| --- | --- |
| `session/new timed out` / `session/load timed out` | 旧版向非 UTF-8 的 stdout 写中文会报错导致无响应；v7+ 已改为 UTF-8 字节级 stdio。若仍出现，看 `bridge-debug.log`，并确认桥接数据目录可写 |
| 等很久才回，或报 `stalled: no activity` | 上游模型在重试（配额或限流）。进度会以思考块持续回传，客户端不会再静默 10 分钟；可看 `[retry]` 提示或服务商的额度 |
| 模型列表为空 / 只有当前模型 | 下拉框一定会显示当前模型。检查 `config.json` 里的 `api_base` / `api_key_env`；若端点没有 `GET /v1/models`，设置 `FREEHAND_BRIDGE_MODELS=model-a,model-b`。调试日志里看 `MODELS_HTTP` / `MODELS_FAIL` |
| 回复结尾出现 `FreeHand 未完成：error` | 模型或端点返回错误，通常是额度不足或模型不可用；检查服务商配置、换模型或等额度刷新 |
| 切换模型没生效 | 只接受合法的模型值，非法值会被忽略。可在 `bridge-debug.log` 里看 `SET_MODEL` |
| 旧对话上下文丢了 | 桥接数据目录变了，或 FreeHand 清理了该会话；桥接会自动开启新会话并提示 |
| 想手动检查桥接 | 运行下方测试，或直接把 ACP JSON-RPC 行管道输入 `bridge.py` |

更深入的调试：设置 `FREEHAND_BRIDGE_DEBUG=1`，重启 DS Bot，查看 `bridge-home\bridge-debug.log`。

## 测试

```powershell
python -m unittest discover -s tests -v
```

测试是离线的：在随机本地端口启动一个假的 OpenAI 兼容模型端点（同时模拟 Chat Completions 与 Responses 两种格式），完全按 DS Bot 的 ACP 方式驱动桥接，不调用真实模型、不花额度。`tests/test_generic.py` 用自带假 CLI 覆盖非 ACP 入口（`ask` 命令行与 `mcp` 服务器）。桥接测试优先使用本机已安装的 FreeHand，找不到时自动改用自带的假命令行（`tests/fake_freehand.py`，设 `FREEHAND_TEST_FAKE=1` 可强制使用），因此整组测试在任何机器和 CI 上都能跑。

持续集成：本仓库已通过 [`.github/workflows/ci.yml`](.github/workflows/ci.yml) 在 GitHub Actions 上运行语法检查和完整的离线测试（辅助函数测试 + 桥接测试 + 通用 CLI/MCP 测试）；同一份内容保留在 [`examples/github-actions-ci.yml`](examples/github-actions-ci.yml)，方便 fork 或其他 ACP 项目复制使用（推送 workflow 文件需要带 `workflow` 权限的令牌）。

## 已知限制

- 支持图片：ACP 模式会接收用户附带的图片（每条最多 8 张、每张 16 MB 以内）并交给 FreeHand，由它通过自己的 transcript 机制查看；MCP 模式目前只收文本任务。不提供 ACP 侧的 MCP server、终端或文件系统扩展能力（单独的 `bridge.py mcp` 模式只是一个只有 `freehand_run` / `freehand_list_models` 的小型 MCP 服务器）。
- 依赖 FreeHand 的 `--json` 事件流；如果 FreeHand 改动事件结构，解析器可能需要同步更新。
- 每条用户消息会启动一个 `freehand -p` 进程（续聊走 `--resume`），冷启动约 1–3 秒。
- 实时模型发现只支持 OpenAI 风格的 `GET /v1/models`；认证方式不同的服务商（例如 Anthropic）请依赖 FreeHand 的保存/缓存列表或 `FREEHAND_BRIDGE_MODELS`。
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
CHANGELOG.md            版本变更记录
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
