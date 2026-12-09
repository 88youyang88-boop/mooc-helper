"""断点续挂：记录哪些小节已经挂完、每门课累计挂了多久。

多线程（并行挂多门课）会同时写这个文件，所以所有读写都加锁。
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

SCHEMA = {"finished": {}, "minutes": {}, "sections": {}, "lessons": {}}


class State:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()
        self.data: dict[str, Any] = json.loads(json.dumps(SCHEMA))
        if path.exists():
            try:
                self.data.update(json.loads(path.read_text(encoding="utf-8")))
            except Exception:
                pass
        self.data.setdefault("finished", {})
        self.data.setdefault("minutes", {})
        self.data.setdefault("sections", {})
        self.data.setdefault("lessons", {})

    # ---- 小节（按平台 lessonId 记） ----
    def lesson_key(self, course: str, lesson_id: str) -> str:
        return f"{course}::{lesson_id}"

    def lesson_done(self, course: str, lesson_id: str) -> bool:
        with self._lock:
            return self.lesson_key(course, lesson_id) in self.data["lessons"]

    def mark_lesson(self, course: str, lesson_id: str) -> None:
        with self._lock:
            self.data["lessons"][self.lesson_key(course, lesson_id)] = time.strftime(
                "%Y-%m-%d %H:%M:%S"
            )
            self._save_locked()

    def lesson_count(self, course: str) -> int:
        with self._lock:
            return sum(1 for k in self.data["lessons"] if k.startswith(course + "::"))

    # ---- 服务端读数 ----
    def set_server_minutes(self, course: str, minutes: int, extra: dict | None = None) -> None:
        with self._lock:
            srv = self.data.setdefault("server", {})
            srv[course] = {"minutes": int(minutes), "at": time.strftime("%Y-%m-%d %H:%M:%S"),
                           **(extra or {})}
            self._save_locked()

    def server_minutes(self, course: str) -> int | None:
        with self._lock:
            v = (self.data.get("server") or {}).get(course)
            return int(v["minutes"]) if v else None

    def server_total(self) -> int:
        with self._lock:
            return sum(int(v.get("minutes", 0))
                       for v in (self.data.get("server") or {}).values())

    # ---- 完成标记 ----
    def key(self, course: str, section: str) -> str:
        return f"{course}::{section}"

    def is_finished(self, course: str, section: str) -> bool:
        with self._lock:
            return self.key(course, section) in self.data["finished"]

    def mark_finished(self, course: str, section: str) -> None:
        with self._lock:
            self.data["finished"][self.key(course, section)] = time.strftime(
                "%Y-%m-%d %H:%M:%S"
            )
            self._save_locked()

    # ---- 时长累计 ----
    def add_minutes(self, course: str, minutes: float) -> None:
        with self._lock:
            self.data["minutes"][course] = round(
                self.data["minutes"].get(course, 0.0) + minutes, 2
            )
            self._save_locked()

    def course_minutes(self, course: str) -> float:
        with self._lock:
            return float(self.data["minutes"].get(course, 0.0))

    def total_minutes(self) -> float:
        with self._lock:
            return round(sum(self.data["minutes"].values()), 2)

    def save(self) -> None:
        with self._lock:
            self._save_locked()

    def _save_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
