from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import yaml

from .paths import app_dir

ROOT = app_dir()

DEFAULTS: dict[str, Any] = {
    "base_url": "https://www.icourse163.org",
    "account": {"storage_state": "state/account.json", "headless": False},
    "browser": {
        "channel": "",
        "slow_mo": 0,
        "locale": "zh-CN",
        "viewport": {"width": 1600, "height": 900},
        "user_agent": None,
    },
    "play": {
        "mode": "fast",
        "speed": None,
        "mute": True,
        "keep_alive_seconds": 45,
        "stall_timeout": 120,
        "max_seconds_per_section": 3600,
        "section_retry": 2,
        "skip_finished": True,
    },
    "targets": {"total_hours": 11.5, "per_course_min_hours": 2.25},
    "courses": [],
}

MODE_SPEED = {"safe": 1.0, "fast": 2.0, "turbo": 8.0}


def _deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


class Config:
    def __init__(self, data: dict[str, Any], path: Path | None = None):
        self.raw = data
        self.path = path

    # ---- 快捷访问 ----
    @property
    def base_url(self) -> str:
        return self.raw["base_url"].rstrip("/")

    @property
    def account(self) -> dict:
        return self.raw["account"]

    @property
    def browser(self) -> dict:
        return self.raw["browser"]

    @property
    def play(self) -> dict:
        return self.raw["play"]

    @property
    def targets(self) -> dict:
        return self.raw["targets"]

    @property
    def courses(self) -> list[dict]:
        return self.raw.get("courses") or []

    @property
    def speed(self) -> float:
        explicit = self.play.get("speed")
        if explicit:
            return float(explicit)
        return MODE_SPEED.get(str(self.play.get("mode", "safe")).lower(), 1.0)

    # ---- 路径 ----
    def path_of(self, rel: str) -> Path:
        p = Path(rel)
        return p if p.is_absolute() else (ROOT / p)

    @property
    def state_path(self) -> Path:
        return self.path_of(self.account["storage_state"])

    @property
    def state_dir(self) -> Path:
        d = self.state_path.parent
        d.mkdir(parents=True, exist_ok=True)
        return d

    # ---- 构造 ----
    @classmethod
    def load(cls, path: str | Path | None = None) -> "Config":
        p = Path(path) if path else ROOT / "config.yaml"
        if not p.exists():
            raise SystemExit(
                f"找不到配置文件 {p}\n先执行: copy config.example.yaml config.yaml"
            )
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        return cls(_deep_merge(DEFAULTS, data), p)
