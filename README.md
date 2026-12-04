<div align="center">
  <h1>wechat-cli</h1>
  <p>macOS 上的微信聊天工具</p>
  <p><a href="#从零开始">从零开始</a> · <a href="docs/setup.md">桌面控制与自动监听</a></p>
</div>

---

## 从零开始

需要 Python 3.10 或更新版本。安装可以从空的 Python 环境开始：

```sh
./scripts/install
.venv/bin/wechat-cli doctor
```

安装并登录 Codex CLI 后，把自己选好的上下文输入给它即可起草：

```sh
printf '%s\n' '朋友：下周末有空吃饭吗' | .venv/bin/wechat-cli draft
```

### 哪些功能需要数据库密钥？

| 想做什么 | 命令 | 需要已有本地数据库和密钥 |
| --- | --- | --- |
| 查环境缺什么 | `doctor` | 否 |
| 用自己提供的文字起草 | `draft` | 否 |
| 列微信窗口 | `windows` | 否 |
| 编译 macOS 发送器 | `build-sender` | 否 |
| 向已校准的窗口发一条指定文字 | `send` | 否 |
| 导出已解密的聊天记录 | `export` | 需要已解密的数据，不再读取密钥 |
| 解密本地数据库 | `decrypt` | 是 |
| 读取聊天历史、监听新消息、自动回复 | `watch` | 是 |

### 自动回复怎么跑

```mermaid
flowchart LR
    A["本地消息源"] --> B["按会话选上下文"]
    B --> C["Codex 起草"]
    C --> D["桌面发送锁"]
    D --> E["微信窗口"]
    E --> F["发送记录确认"]
```

多个会话可以同时监听和起草，桌面发送一次只处理一个。每个会话最多保留 5,000 条本地历史，按近期和相关性挑选起草上下文。支持私聊、群聊、分条发送和失败恢复。语音目前只识别消息类型。

调用 Codex 起草时，选中的上下文、回顾及语气样本会提供给 Codex。数据库、密钥、个人会话配置和日志单独放在本地，不纳入仓库。

[完整配置和命令示例](docs/setup.md) · [联系人记忆模板](docs/memory-example.md)

## Credits

本项目随安装包提供 [fangtimmy/wechat4-db-decrypt](https://github.com/fangtimmy/wechat4-db-decrypt) 的 wxexport 读取、解密和导出模块。感谢 Timmy 与上游贡献者。[固定版本、集成修改和许可证](vendor/wxexport/README.md)。
