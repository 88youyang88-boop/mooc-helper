"""统一处理「开发运行」和「打包成 exe 后」的路径差异。

- res_dir()：只读资源（web/、inject/），打包后在 sys._MEIPASS 里
- app_dir()：可写目录（state/、ui_config.json），打包后是 exe 所在目录
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def res_dir() -> Path:
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base)
    return Path(__file__).resolve().parent.parent


def app_dir() -> Path:
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent
