"""Machine-local paths shared by installed CLI processes."""

import os
from pathlib import Path

PROJECT = Path(os.environ.get("WECHAT_EXPORT_PROJECT", "~/Projects/wechat-export")).expanduser()
STATE = Path(os.environ.get(
    "WECHAT_CLI_STATE", "~/Library/Application Support/wechat-cli"
)).expanduser().resolve()
