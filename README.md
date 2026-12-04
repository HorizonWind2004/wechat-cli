<div align="center">
  <h1>wechat-cli</h1>
  <p>在 macOS 上起草、发送和监听微信会话的本地命令行工具</p>
  <p>
    <a href="#快速开始">快速开始</a> ·
    <a href="#命令一览">命令一览</a> ·
    <a href="#监听与自动回复">监听与自动回复</a> ·
    <a href="#记忆与隐私">记忆与隐私</a> ·
    <a href="docs/setup.md">完整配置</a>
  </p>
</div>

---

wechat-cli 用 [Codex CLI](https://github.com/openai/codex) 起草回复，通过桌面窗口把确认过的文字发进微信，也可以读取本机已有的聊天数据库来监听新消息。所有数据都在本机处理，只有起草用到的上下文会交给 Codex。

## 快速开始

需要 macOS 和 Python 3.10 或更新版本。安装脚本会在仓库里创建 `.venv` 并联网安装两个依赖（`pycryptodome`、`zstandard`）。

```sh
git clone https://github.com/HorizonWind2004/wechat-cli.git
cd wechat-cli
./scripts/install
.venv/bin/wechat-cli doctor
```

`doctor` 列出本机缺少的部分，不读取聊天内容，也不打印密钥。

装好并登录 Codex CLI 后，就可以用自己提供的文字起草一条回复：

```sh
printf '%s\n' '朋友：下周末有空吃饭吗' | .venv/bin/wechat-cli draft
```

想让草稿贴近自己的语气，加 `--voice-file 本地文件.md`。起草使用的模型写在代码里（`gpt-6.2-sol`），Codex 账号需要能调用它。

## 全新安装后能用什么

| 阶段 | 能用的命令 | 还需要准备 |
| --- | --- | --- |
| 只运行了安装脚本 | `doctor` | 无 |
| 加上 Codex CLI | `draft` | 安装并登录 Codex CLI |
| 加上桌面控制 | `windows`、`build-sender`、`send` | 已登录的微信、[Peekaboo](https://github.com/steipete/Peekaboo)、Xcode Command Line Tools，以及屏幕录制和辅助功能权限 |
| 加上本地聊天数据 | `watch`、`decrypt`、`export` | 见下方 `watch` 的前提 |

**全新环境不能直接启用 `watch`。** 它需要以下几项都已经在本机存在：

1. 这台 Mac 上登录过的微信 4.x，以及它的本地数据库目录。
2. 一个本地配置目录，里面有 `config.json`（至少包含 `db_dir`）和与这些数据库对应的密钥文件（默认名 `all_keys.json`）。
3. 已登录的 Codex CLI。
4. 自动发送还需要上表的桌面控制条件，并先运行 `build-sender`。

本仓库不包含获取或生成数据库密钥的功能，也不修改微信客户端。没有密钥文件时，请使用 `draft` 和 `send`。

## 命令一览

| 命令 | 作用 | 读取本地数据库 |
| --- | --- | --- |
| `doctor [--project DIR]` | 检查 Codex、Peekaboo、Xcode 工具、配置、密钥文件和发送器是否就绪 | 否 |
| `draft [--voice-file FILE]` | 根据标准输入的对话文字起草回复 | 否 |
| `windows` | 列出微信窗口及坐标 | 否 |
| `build-sender` | 把 macOS 发送器编译到本机状态目录 | 否 |
| `send --chat NAME --target ...` | 把标准输入的文字发到已校准的窗口 | 否 |
| `watch --chat NAME ...` | 监听一个会话，起草或自动回复 | 是，需要密钥文件 |
| `decrypt` | 用已有密钥解密数据库的本地副本 | 是，需要密钥文件 |
| `export --name NAME --out DIR` | 从已解密的数据导出会话 | 只读已解密的数据 |

每个命令都支持 `--help`。`send` 和 `watch --auto-send` 用同一组 10 个数字描述目标窗口：

```text
PID WINDOW_ID X Y WIDTH HEIGHT COMPOSER_X COMPOSER_Y BUTTON_X BUTTON_Y
```

```sh
printf '%s' '这是一条已核对的消息' |
  .venv/bin/wechat-cli send --chat '精确会话名' \
    --target PID WINDOW_ID X Y WIDTH HEIGHT COMPOSER_X COMPOSER_Y BUTTON_X BUTTON_Y
```

`send` 的回执只说明点击已发出，消息是否送达要在微信里确认。见[坐标怎么取](docs/setup.md#怎样取得十个数字)和 [watch 参数速查](docs/setup.md#watch-参数速查)。

## 监听与自动回复

```mermaid
flowchart LR
    A["本地数据库"] --> B["按会话选上下文"]
    B --> C["Codex 起草"]
    C --> D["桌面发送锁"]
    D --> E["微信窗口"]
    E --> F["发送记录确认"]
```

按三步启用，每一步确认无误再进行下一步：

```sh
CLI=.venv/bin/wechat-cli
DATA_PROJECT=/path/to/local-config-dir

# 1. 只加载历史并报告条数，不起草也不发送
"$CLI" watch --project "$DATA_PROJECT" --chat '精确会话名' --inventory

# 2. 持续监听，只把草稿打印到终端
"$CLI" watch --project "$DATA_PROJECT" --chat '精确会话名' --seconds 0

# 3. 确认草稿质量后再开启自动发送
"$CLI" watch --project "$DATA_PROJECT" --chat '精确会话名' --seconds 0 \
  --auto-send PID WINDOW_ID X Y WIDTH HEIGHT COMPOSER_X COMPOSER_Y BUTTON_X BUTTON_Y
```

- `--seconds` 默认 300，`0` 表示一直监听。群聊加 `--group`。
- 省略 `--project` 时使用 `WECHAT_EXPORT_PROJECT`，再退回 `~/Projects/wechat-export`。
- 输出是逐行 JSON 事件。不带 `--auto-send` 时草稿出现在 `draft` 事件里，自动发送以 `reply_confirmed` 事件作为送达依据。
- 每个会话最多保留 5,000 条文字历史。起草时选取最近 120 条、至多 32 条与新消息相关的旧消息，以及本人最近的 12 条发言作为语气样本。
- 多个会话可以各开一个进程同时监听，桌面发送一次只处理一个。多行草稿会分条发送。
- 对方发来 `/stop`、「别回了」这类消息时，该进程停止自动回复。
- 语音只识别消息类型，不转写内容。

## 记忆与隐私

每个会话可以有一份自己的记忆文件（共同经历、近期话题、会话边界）和一份语气规则，启动时用 `--memory-file`、`--voice-file` 指定：

```sh
.venv/bin/wechat-cli watch --project "$DATA_PROJECT" --chat '小林' --seconds 0 \
  --memory-file "$HOME/Library/Application Support/wechat-cli/memory/小林.md"
```

可以从 [虚构示例](docs/memory-example.md) 开始写。真实记忆放在仓库之外。CLI 不会自动按会话名匹配文件；启动时显式传入 `--memory-file`，用 `ready` 里的 `memory_source` 核对加载结果。见[带记忆的自动回复完整示例](docs/setup.md#带记忆的自动回复完整示例)。

数据的去向：

- **留在本机**：数据库、密钥、`config.json`、记忆和语气文件、导出的聊天记录。`watch` 在状态目录里使用临时的数据库副本，正常退出时删除。
- **交给 Codex**：`draft` 发送标准输入的文字和语气文件。`watch` 发送上面选出的会话上下文，以及记忆文件和语气文件的全文。只把愿意用于该会话的内容写进这些文件。
- **本机日志**：`watch` 在状态目录写入 `wechat-harness-events.jsonl`，记录会话名、事件类型和消息编号，不记录消息正文。
- **状态目录**：默认 `~/Library/Application Support/wechat-cli`，可用 `WECHAT_CLI_STATE` 覆盖。
- **Git**：`.gitignore` 采用白名单，只跟踪列出的源码和文档，并显式排除 `memory/`、`memories/`、`config.json`、`all_keys.json` 等本地文件。

自动回复会以你的身份向真人发送消息。请只在对方知情的会话里开启，并保留随时停止进程的手段。

## 仓库结构

```text
src/wechat_cli/     CLI、监听、发送进程和 Swift 发送器源码
vendor/wxexport/    上游的读取、解密和导出模块及其许可证
scripts/install     安装脚本
docs/               配置说明、记忆示例和项目规则
```

## 致谢与许可证

读取、解密和导出功能来自 [fangtimmy/wechat4-db-decrypt](https://github.com/fangtimmy/wechat4-db-decrypt) 的 wxexport 模块，感谢 Timmy 与上游贡献者。这部分代码位于 `vendor/wxexport/`，沿用上游的 [WTFPL v2 许可证](vendor/wxexport/LICENSE)，随安装包一起分发。固定的上游版本和集成时所做的修改记录在 [vendor/wxexport/README.md](vendor/wxexport/README.md)，其中不包含账号数据、密钥获取和客户端修改模块。
