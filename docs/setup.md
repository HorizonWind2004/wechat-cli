# 本机配置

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

`doctor` 会检查该目录下的 `config.json`、配置指定的数据库位置和本地密钥文件是否存在，检查不会打印密钥内容。库存检查成功后，再给 `watch` 追加：

```text
--auto-send PID WINDOW_ID X Y WIDTH HEIGHT COMPOSER_X COMPOSER_Y BUTTON_X BUTTON_Y
```

群聊加 `--group`；专属回顾和私人规则可用 `--memory-file`、`--voice-file` 指定本地文件。以 `reply_confirmed` 作为发送确认。进程内待发队列会在退出后消失，`--after-sent-id` 可从已确认的己方发出记录接续。

运行状态默认在 `~/Library/Application Support/wechat-cli`，可用 `WECHAT_CLI_STATE` 覆盖。多个进程要共享同一个状态目录才能共用桌面发送锁。

## 解密与导出

用现有密钥解密本地副本，再按会话名导出。为避免相对路径跟着安装位置变化，请在本地配置中为 `db_dir`、`keys_file`、`decrypted_dir` 使用绝对路径。

```sh
export WXEXPORT_CONFIG="/absolute/path/to/local/config.json"
.venv/bin/wechat-cli decrypt
.venv/bin/wechat-cli export --name '精确会话名' --out '/absolute/path/to/local/export'
```

配置、密钥和明文输出均留在本地。上游的来源、固定版本和授权见 [wxexport 署名与许可证](../vendor/wxexport/README.md)。

## 给每个会话留一份记忆

以 [虚构示例](memory-example.md) 为起点，在私人目录里给每个会话各存一份 Markdown。启动时核对聊天窗口标题与记忆文件对应：

```sh
.venv/bin/wechat-cli watch --chat '小林' --seconds 0 \
  --memory-file "$HOME/Library/Application Support/wechat-cli/memory/小林.md"
```

另一个联系人使用自己的文件和监听进程。群聊只用该群的共同记忆。适合写进回顾的是共同经历、近期话题和明确的会话边界；语气和长期回复规则也可另用 `--voice-file`。回顾会提供给 Codex 起草，所以只保留愿意用于该会话的内容。真实回顾和路径配置留在本地。
