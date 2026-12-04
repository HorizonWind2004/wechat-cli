"""Machine-local state shared by installed CLI processes."""

import os
from pathlib import Path

STATE = Path(os.environ.get(
    "WECHAT_CLI_STATE", "~/Library/Application Support/wechat-cli"
)).expanduser().resolve()
