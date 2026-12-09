#!/usr/bin/env python
"""挂课宝 CLI

用法：
    python run.py login                 # 首次登录（人工扫码/过滑块），落地会话
    python run.py discover              # 抓「我的课程」列表 → state/courses.json
    python run.py run                   # 按 config.yaml 顺序挂全部课
    python run.py run --course 0        # 只挂第 1 门
    python run.py run --limit 2         # 每门只挂前 2 节（先小样验证）
    python run.py report                # 抓学习时长 + 6 张截图 + 对账表
    python run.py all                   # run + report
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from mooc.browser import Session
from mooc.config import Config
from mooc.driver import Driver
from mooc.report import Reporter
from mooc.state import State

ROOT = Path(__file__).resolve().parent


def log(msg: str = "") -> None:
    print(msg, flush=True)


# ---------------- login ----------------

def cmd_login(cfg: Config) -> int:
    with Session(cfg, log) as s:
        page = s.page
        log("[i] 打开登录页……请在浏览器里完成登录（扫码/账号密码/滑块）")
        page.goto(f"{cfg.base_url}/member/login.htm", wait_until="domcontentloaded")
        deadline = time.time() + 600
        while time.time() < deadline:
            try:
                # 登录后 header 会换成「个人中心 / 我的课程 / 退出」
                body = page.locator("body").inner_text()
            except Exception:
                body = ""
            logged = ("个人中心" in body) or ("我的课程" in body) or ("退出" in body)
            if logged:
                log("[✓] 检测到已登录")
                break
            page.wait_for_timeout(1500)
        else:
            log("[!] 10 分钟内没检测到登录成功，仍尝试保存当前会话")
        s.save_state()
    return 0


# ---------------- discover ----------------

def cmd_discover(cfg: Config) -> int:
    with Session(cfg, log) as s:
        page = s.page
        page.goto(f"{cfg.base_url}/mycourse/learning.htm", wait_until="domcontentloaded")
        page.wait_for_timeout(4000)
        found = []
        for sel in ("a[href*='/learn/']", ".course-card a", ".j-courseCard a"):
            try:
                loc = page.locator(sel)
                for i in range(loc.count()):
                    el = loc.nth(i)
                    href = el.get_attribute("href") or ""
                    if "/learn/" not in href:
                        continue
                    title = ""
                    try:
                        title = (el.inner_text() or "").strip().split("\n")[0]
                    except Exception:
                        pass
                    item = {"name": title[:40], "term_url": href}
                    if href not in [x["term_url"] for x in found]:
                        found.append(item)
            except Exception:
                continue
        out = ROOT / "state" / "courses.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(found, ensure_ascii=False, indent=2), encoding="utf-8")
        log(f"[i] 抓到 {len(found)} 门课 -> {out}")
        for i, x in enumerate(found):
            log(f"  {i}. {x['name']}  {x['term_url']}")
        log("\n把需要的 term_url 贴进 config.yaml 的 courses 列表即可。")
    return 0


# ---------------- run ----------------

def cmd_run(cfg: Config, only: int | None = None, limit: int | None = None) -> int:
    state = State(cfg.state_dir / "progress.json")
    courses = cfg.courses
    if only is not None:
        if only >= len(courses):
            log(f"[!] --course {only} 越界，只有 {len(courses)} 门")
            return 2
        courses = [courses[only]]

    log(f"[i] 播放模式 {cfg.play.get('mode')} → {cfg.speed}x，共 {len(courses)} 门课")
    with Session(cfg, log) as s:
        drv = Driver(cfg, s, state, log)
        for c in courses:
            drv.run_course(c, limit_sections=limit)
        s.save_state()
        log(
            f"\n[i] 本地累计：总 {state.total_minutes() / 60:.2f} 小时 / "
            f"目标 {cfg.targets['total_hours']} 小时"
        )
        for c in cfg.courses:
            mins = state.course_minutes(c.get("name", ""))
            log(f"    - {c.get('name')}: {mins / 60:.2f} 小时")
    return 0


# ---------------- report ----------------

def cmd_report(cfg: Config) -> int:
    with Session(cfg, log) as s:
        Reporter(cfg, s, log).run()
        s.save_state()
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="中国大学MOOC 自动挂课")
    ap.add_argument("cmd", choices=["login", "discover", "run", "report", "all"])
    ap.add_argument("--config", default=str(ROOT / "config.yaml"))
    ap.add_argument("--course", type=int, default=None, help="只挂第 N 门（从 0 开始）")
    ap.add_argument("--limit", type=int, default=None, help="每门只挂前 N 节")
    a = ap.parse_args(argv)

    cfg = Config.load(a.config)
    if a.cmd == "login":
        return cmd_login(cfg)
    if a.cmd == "discover":
        return cmd_discover(cfg)
    if a.cmd == "run":
        return cmd_run(cfg, a.course, a.limit)
    if a.cmd == "report":
        return cmd_report(cfg)
    if a.cmd == "all":
        cmd_run(cfg, a.course, a.limit)
        return cmd_report(cfg)
    return 1


if __name__ == "__main__":
    sys.exit(main())
