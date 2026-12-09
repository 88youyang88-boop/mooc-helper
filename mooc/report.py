from __future__ import annotations

import csv
import re
import time
from pathlib import Path
from typing import Any

from .browser import Session
from .config import Config
from .selectors import SEL, first_present

PATTERNS = {
    "lesson_progress": r"课时学习进度[：:\s]*(\d+)\s*/\s*(\d+)",
    "video_minutes": r"视频学习时长[：:\s]*(\d+)\s*分",
    "video_count": r"视频观看个数[：:\s]*(\d+)\s*个",
    "total_time": r"学习时长\s*(\d+)\s*时\s*(\d+)\s*分",
}


def parse_stats(text: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    m = re.search(PATTERNS["lesson_progress"], text)
    if m:
        out["progress"] = f"{m.group(1)}/{m.group(2)}"
    m = re.search(PATTERNS["video_minutes"], text)
    if m:
        out["minutes"] = int(m.group(1))
    m = re.search(PATTERNS["video_count"], text)
    if m:
        out["count"] = int(m.group(1))
    m = re.search(PATTERNS["total_time"], text)
    if m:
        out["total_minutes"] = int(m.group(1)) * 60 + int(m.group(2))
    return out


class Reporter:
    def __init__(self, cfg: Config, session: Session, log=print):
        self.cfg = cfg
        self.s = session
        self.page = session.page
        self.log = log
        self.out_dir = cfg.path_of("state/shots")
        self.out_dir.mkdir(parents=True, exist_ok=True)

    def shot_personal_center(self) -> Path | None:
        """截图1：点「个人中心 → 我的课程」后的页面（课程列表 + 学习总时长 + 用户名）。"""
        self.log("[i] 打开「我的课程」页")
        try:
            self.page.goto(f"{self.cfg.base_url}/", wait_until="domcontentloaded")
            self.page.wait_for_timeout(4000)

            # 右上角「个人中心」→ 进入个人主页
            href = self.page.evaluate(
                """() => {
                    let out = '';
                    document.querySelectorAll('a').forEach(a => {
                        const t = (a.innerText || '').trim();
                        if (t === '个人中心' || t === '我的课程') out = a.href;
                    });
                    return out;
                }"""
            )
            if href:
                self.page.goto(href, wait_until="domcontentloaded")
                self.page.wait_for_timeout(5000)

            # 再点「我的课程」切到课程列表
            txt = self.page.locator("body").inner_text()
            if "我的课程" in txt and "学习时长" not in txt:
                btn = self.page.get_by_text("我的课程", exact=True).first
                if btn.count() and btn.is_visible():
                    btn.click(timeout=4000)
                    self.page.wait_for_timeout(5000)
                    self.log("[i] 已点击「我的课程」")
        except Exception as e:  # noqa: BLE001
            self.log(f"[!] 打开个人中心出错：{e}")

        p = self.out_dir / "shot0_个人中心.png"
        self.page.screenshot(path=str(p), full_page=False)
        try:
            body = self.page.locator("body").inner_text()
            hits = [k for k in ("学习时长", "我的课程", "课程(") if k in body]
            self.log(f"[i] 个人中心截图完成，页面含：{'、'.join(hits) or '（未识别到关键信息）'}")
        except Exception:
            pass
        return p

    def shot_course_time(self, idx: int, course: dict) -> dict[str, Any]:
        """截图2~6：单门课的学习时长弹窗 + 抓数（和新界面用同一套读取逻辑）。"""
        from .stat import read_study

        name = course.get("name", f"course{idx}")
        self.log(f"[i] {idx + 1}. {name} 抓学习时长")
        self.page.goto(course["term_url"], wait_until="domcontentloaded")
        self.page.wait_for_timeout(4000)
        # 学习时长在播放页右上角，先进播放器
        for label in ("继续学习", "开始学习", "继续播放"):
            try:
                btn = self.page.get_by_text(label, exact=False).first
                if btn.count() and btn.is_visible():
                    btn.click(timeout=5000)
                    self.page.wait_for_timeout(5000)
                    break
            except Exception:
                continue

        got = read_study(self.page, self.log, verbose=False)
        stats: dict[str, Any] = {
            "course": name,
            "minutes": int(got.get("video_minutes") or 0),
            "progress": got.get("progress", ""),
            "count": got.get("video_count", 0),
        }
        safe = re.sub(r"[\\/:*?\"<>|]", "_", name)[:40]
        p = self.out_dir / f"shot{idx + 1}_{safe}.png"
        self.page.screenshot(path=str(p), full_page=False)
        stats["shot"] = str(p)
        self.log(f"  -> 平台 {stats['minutes']} 分钟，课时 {stats['progress'] or '?'}")
        return stats

    def run(self) -> dict[str, Any]:
        result: dict[str, Any] = {"courses": []}
        center = self.shot_personal_center()
        if center:
            result["center"] = "/shots/" + Path(center).name
        for i, c in enumerate(self.cfg.courses):
            if "REPLACE" in (c.get("term_url") or ""):
                continue
            try:
                result["courses"].append(self.shot_course_time(i, c))
            except Exception as e:
                self.log(f"  [!] {c.get('name')} 抓取异常：{e}")

        # ---- 对账 ----
        total = sum(int(x.get("minutes", 0)) for x in result["courses"])
        need = int(float(self.cfg.targets["total_hours"]) * 60)
        per_min = int(float(self.cfg.targets["per_course_min_hours"]) * 60)
        result["sum_minutes"] = total
        result["need_minutes"] = need

        lines = ["| 课程 | 课时进度 | 视频学习时长(分) | 观看个数 | 达标 |", "|---|---|---|---|---|"]
        for x in result["courses"]:
            ok = "✅" if int(x.get("minutes", 0)) >= per_min else "❌"
            lines.append(
                f"| {x.get('course')} | {x.get('progress', '?')} | "
                f"{x.get('minutes', 0)} | {x.get('count', 0)} | {ok} |"
            )
        lines.append(f"| **合计** |  | **{total}** |  | 需 ≥ {need} |")

        md = self.cfg.path_of("state/学习时长对账.md")
        md.write_text("\n".join(lines) + "\n", encoding="utf-8")

        csv_path = self.cfg.path_of("state/学习时长对账.csv")
        with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["课程", "课时进度", "视频学习时长(分钟)", "观看个数", "截图"])
            for x in result["courses"]:
                w.writerow([x.get("course"), x.get("progress"), x.get("minutes"),
                            x.get("count"), x.get("shot")])
        result["report_md"] = str(md)
        # 给界面用的：图片 URL + 每门课的数字
        result["shots"] = [
            {
                "course": x.get("course"),
                "img": "/shots/" + Path(x["shot"]).name if x.get("shot") else "",
                "minutes": int(x.get("minutes", 0)),
                "progress": x.get("progress", ""),
                "count": x.get("count", 0),
            }
            for x in result["courses"] if x.get("shot")
        ]
        self.log("\n" + "\n".join(lines))
        return result
