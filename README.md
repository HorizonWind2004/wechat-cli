<div align="center">
  <h1>wechat-cli</h1>
  <p><strong>本地微信聊天助手 · macOS</strong></p>
  <p>每个会话单独读消息、记上下文、起草。多个会话共用一个发送队列。</p>
  <p><a href="#快速开始">快速开始</a> · <a href="#怎么运行">怎么运行</a> · <a href="#已知边界">已知边界</a></p>
</div>

---

## 快速开始

需要 macOS、已登录的微信、Peekaboo、Xcode Command Line Tools、Codex CLI，以及现有的 `wxexport` Python 环境与本地数据配置。先用**只起草**模式：

```sh
cd ~/Projects/wechat-cli
export WECHAT_EXPORT_PROJECT="$HOME/Projects/wechat-export"
PYTHON="$WECHAT_EXPORT_PROJECT/.venv/bin/python"

"$PYTHON" outputs/wechat_draft_harness.py --chat '精确会话名' --seconds 0
```

群聊加 `--group`。可用 `--inventory` 只检查匹配和历史数量。专属回顾用 `--memory-file /path/to/recap.md`，语气与会话规则用 `--voice-file /path/to/style.md`。两者均为本地可选文件，请给每个会话指定对应的文件。按 Ctrl+C 停止监听。

### 开启自动回复

```sh
mkdir -p work
xcrun swiftc -O -D WECHAT_RETURN_SEND outputs/wechat_fixed_sender.swift -o work/wechat-return-sender
peekaboo window list --pid PID
```

打开目标的独立聊天窗口并核对标题。下列大写占位符替换成实际值。坐标使用 macOS 桌面坐标。

```sh
"$PYTHON" outputs/wechat_draft_harness.py --chat '精确会话名' --seconds 0 \
  --auto-send PID WINDOW_ID X Y WIDTH HEIGHT COMPOSER_X COMPOSER_Y BUTTON_X BUTTON_Y
```

多个会话各运行一个进程。每个进程独立起草，发送前共用一把桌面锁。以 `reply_confirmed` 判断发送成功。`--after-sent-id` 可从一条已确认的己方发出记录接续。Peekaboo 与发送器所需权限在 macOS 系统设置中授予。

## 怎么运行

```mermaid
flowchart LR
    A["微信本地记录"] --> B["按会话筛选上下文"]
    B --> C["Codex 起草"]
    C --> D["桌面发送锁"]
    D --> E["核对窗口与草稿"]
    E --> F["微信记录确认"]
```

| 环节 | 默认行为 |
| --- | --- |
| 历史 | 每个会话本地最多保留 5,000 条，起草时选最近 120 条、相关旧消息最多 32 条和本轮来信最多 8 条 |
| 语气 | 优先参考同一会话最近 12 条己方消息，排除日志中可识别的自动回复 |
| 起草 | GPT‑6.2 Sol · Fast · Low，支持私聊和区分发言人的群聊 |
| 发送 | 多行拆成多条，上一条确认后随机等 1～5 秒 |
| 恢复 | 未确认的回复留在队列，重试前先查发送记录，避免重复发送 |

## 已知边界

- 能识别语音消息，暂不转写，也不发送语音。
- 窗口遮挡、人工编辑和已有的其他草稿可能使发送暂缓。待发队列保存在进程内。
- 本仓库依赖已有的本地微信数据和 wxexport 环境，不包含数据采集或账号登录设置。
- 私聊、群聊和多窗口功能来自本地使用的 Harness。这个整理版尚未重新进行微信实聊验证。

Git 白名单仅收录源码和文档。本地配置、会话规则、数据库、回顾、密钥、日志、截图和编译产物不纳入版本控制。发送及起草所需的本地记录仍会保存在用户指定的环境中。
