# 本机配置

[README](../README.md) 说明每个命令需要什么。这里是桌面控制、本地数据和记忆文件的具体步骤。

## 桌面控制

需要已登录的微信、Peekaboo 和 Xcode Command Line Tools。通过 macOS 系统设置为实际发起操作的进程授予所需的屏幕录制和辅助功能权限。

```sh
.venv/bin/wechat-cli doctor
.venv/bin/wechat-cli windows
.venv/bin/wechat-cli build-sender
```

开启目标的独立聊天窗口。窗口标题、窗口 ID、进程 ID 和桌面坐标必须对应当前窗口。打开聊天后确认输入框和右下方发送按钮的坐标。将以下大写占位符替换成实际值。

```sh
printf '%s' '这是一条已核对的消息' |
  .venv/bin/wechat-cli send --chat '精确会话名' \
    --target PID WINDOW_ID X Y WIDTH HEIGHT COMPOSER_X COMPOSER_Y BUTTON_X BUTTON_Y
```

`send` 的回执只表示发出了输入事件，需要在微信里亲自确认消息气泡。该命令不读数据库。

### 怎样取得十个数字

先双击会话，把它打开成独立聊天窗口。主窗口标题通常只是「微信」，不能代替精确会话名。用下面的命令查看带 ID 的窗口清单：

```sh
peekaboo window list --app /Applications/WeChat.app --json
# 如果有两个微信副本，先查进程，再按选中的 PID 列窗口
# 也可用 .venv/bin/wechat-cli windows --pid PID
pgrep -x WeChat
peekaboo window list --pid PID --json
```

在 JSON 中，从**同一个微信进程**的清单挑出 `window_title` 与 `--chat` 完全一致的条目：

| 位置 | 参数 | 从哪取 |
| --- | --- | --- |
| 1 | `PID` | `data.target_application_info.pid`，微信进程 ID |
| 2 | `WINDOW_ID` | 条目的 `window_id`，独立聊天窗口 ID |
| 3–6 | `X Y WIDTH HEIGHT` | 条目的 `bounds.x`、`bounds.y`、`bounds.width`、`bounds.height` |
| 7–8 | `COMPOSER_X COMPOSER_Y` | 输入框内可以落文字光标的位置 |
| 9–10 | `BUTTON_X BUTTON_Y` | 发送按钮中心。当前发送器用回车发送，仍会检查这一点属于同一窗口 |

所有坐标都用**屏幕桌面坐标**。可按 `⌘⇧4`，把十字准星分别移到输入框和发送按钮，读旁边的数字，按 Esc 退出。别填截图内像素坐标，也别只填相对窗口左上角的偏移。多屏或缩放时，先确认窗口边界和准星读数使用同一套坐标。

举例：如果窗口边界是 `800 180 420 640`，准星在输入框读到 `840 735`，在发送按钮读到 `1160 790`，十个参数可以写成：

```text
12345 67890 800 180 420 640 840 735 1160 790
```

这些是虚构数字。两个目标点必须都在窗口内，且彼此不同。微信重开、窗口关闭后重开、窗口高度变化或桌面布局改变时，重新取值。移动或部分宽度变化时程序可能重新换算坐标，但最好重新核对输入位置；遮挡时会暂缓。

## 可选：接入已有的本地聊天数据

读取器和导出器随 CLI 一起安装。`watch` 需要已授权的本地数据库配置。本仓库没有获取或生成微信数据库密钥的功能。没有对应密钥时，不能从空白环境直接启用 `watch`。可以先用上面的桌面模式或 README 中的 `draft`。官方导出或用户自行提供的文字可以交给 `draft`，不会变成实时消息源。

如果已经有可用的数据源，安装一次即可。用 `--project` 指明存有配置的目录：

```sh
DATA_PROJECT=/path/to/local-wxexport
./scripts/install
CLI=.venv/bin/wechat-cli
"$CLI" doctor --project "$DATA_PROJECT"
"$CLI" watch --project "$DATA_PROJECT" --chat '精确会话名' --inventory
"$CLI" watch --project "$DATA_PROJECT" --chat '精确会话名' --seconds 0
```

省略 `--project` 时，`doctor` 和 `watch` 使用环境变量 `WECHAT_EXPORT_PROJECT`，再退回 `~/Projects/wechat-export`。

`doctor` 会检查该目录下的 `config.json`、配置指定的数据库位置和本地密钥文件是否存在，检查不会打印密钥内容。`--inventory` 只加载历史并报告条数。不带 `--auto-send` 的 `watch` 只把草稿作为 `draft` 事件打印到终端。确认草稿后，再给 `watch` 追加：

```text
--auto-send PID WINDOW_ID X Y WIDTH HEIGHT COMPOSER_X COMPOSER_Y BUTTON_X BUTTON_Y
```

群聊加 `--group`；专属回顾和私人规则可用 `--memory-file`、`--voice-file` 指定本地文件。以 `reply_confirmed` 作为发送确认。进程内待发队列会在退出后消失，`--after-sent-id` 可从已确认的己方发出记录接续。

运行状态默认在 `~/Library/Application Support/wechat-cli`，可用 `WECHAT_CLI_STATE` 覆盖。多个进程要共享同一个状态目录才能共用桌面发送锁。

### `watch` 参数速查

| 参数 | 用法 |
| --- | --- |
| `--chat TITLE` | 必填，用微信里显示的精确标题，含空格时加引号 |
| `--group` | 目标为群聊时添加；私聊省略 |
| `--project DIR` | 本地数据配置目录，包含 `config.json`；省略时见上文默认值 |
| `--memory-file FILE` | 对应会话的本地 UTF-8 Markdown 回顾，可选。每次启动读取一次 |
| `--voice-file FILE` | 本地语气和回复规则，可选。每次启动读取一次 |
| `--inventory` | 检查目标和历史条数后退出；不能与自动发送同用 |
| `--seconds N` | 默认监听 300 秒，填 `0` 持续运行，按 Ctrl+C 停止 |
| `--auto-send` | 后接上述十个数字；省略时只在终端输出草稿 |
| `--after-sent-id ID` | 仅自动发送可用。填同会话 `message_0.db` 内一条已确认的己方发出记录的本地 ID。会处理接续点之后的来信；普通启动从启动后的消息开始 |
| `--mouse-focus` | 用鼠标点击可见的目标标题栏切换会话，核对标题后发送；不能与 `--foreground-only` 同用 |
| `--foreground-only` | 仅当目标聊天已在前台时发送，不主动切窗口。也可用于 `send` |
| `--sender FILE` | 覆盖 Swift 发送器路径。默认是状态目录下的 `wechat-return-sender` |
| `--scratch DIR` | 覆盖临时数据库和事件日志目录；桌面锁仍由 `WECHAT_CLI_STATE` 决定 |

终端里的 `ready` 表示监听已启动，`draft` 表示生成了草稿，`reply_confirmed` 表示微信记录确认发出。`send_deferred` 或 `delivery_unconfirmed` 表示暂缓或未确认，检查遮挡、草稿和窗口位置后再判断，别直接手动重发。

## 解密与导出

用现有密钥解密本地副本，再按会话名导出。未设置 `WXEXPORT_CONFIG` 时，这两个命令读取上述默认目录里的 `config.json`。为避免相对路径跟着安装位置变化，请在本地配置中为 `db_dir`、`keys_file`、`decrypted_dir` 使用绝对路径。

```sh
export WXEXPORT_CONFIG="/absolute/path/to/local/config.json"
.venv/bin/wechat-cli decrypt
.venv/bin/wechat-cli export --name '精确会话名' --out '/absolute/path/to/local/export'
```

配置、密钥和明文输出均留在本地。上游的来源、固定版本和授权见 [wxexport 署名与许可证](../vendor/wxexport/README.md)。

## 给每个会话留一份记忆

以 [虚构示例](memory-example.md) 为起点，在私人目录里给每个会话各存一份 Markdown。启动时核对聊天窗口标题与记忆文件对应：

```sh
.venv/bin/wechat-cli watch --project "$DATA_PROJECT" --chat '小林' --seconds 0 \
  --memory-file "$HOME/Library/Application Support/wechat-cli/memory/小林.md"
```

`--memory-file` 要显式指定，不会自动从目录里按名字匹配。启动后看 `ready` 的 `memory_source` 和 `memory_chars` 确认加载；改了记忆后，重启该会话的监听生效。另一个联系人使用自己的文件和监听进程。群聊只用该群的共同记忆。适合写进回顾的是共同经历、近期话题和明确的会话边界；语气和长期回复规则也可另用 `--voice-file`。回顾会提供给 Codex 起草，所以只保留愿意用于该会话的内容。真实回顾和路径配置留在本地。

### 带记忆的自动回复完整示例

先替换配置目录、精确会话名、记忆路径和十个数字。确认只起草的效果后，**先停掉该会话的起草进程**，再运行自动发送版本：

```sh
CLI=.venv/bin/wechat-cli
DATA_PROJECT=/path/to/local-config-dir
CHAT='小林'
MEMORY="$HOME/Library/Application Support/wechat-cli/memory/小林.md"

"$CLI" watch --project "$DATA_PROJECT" --chat "$CHAT" --seconds 0 \
  --memory-file "$MEMORY" \
  --auto-send 12345 67890 800 180 420 640 840 735 1160 790
```

第一次启用时不加 `--after-sent-id`，只回复新来信。再次接入另一人时换会话名、记忆文件和窗口参数。各进程共享同一个 `WECHAT_CLI_STATE`，发送时才会共用桌面锁。

同一个状态目录内，所有单条发送和自动回复共用全局间隔。一次发送尝试结束后至少等 2 秒，才开始下一次窗口或发送操作。
