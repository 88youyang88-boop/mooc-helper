#!/usr/bin/env python
"""抓包：把真实播放时的接口请求全部录下来，供 heartbeat.py 回放。

用法：
    py -3 capture.py --course 0              # 录第 1 门课，逐节开 4 秒
    py -3 capture.py --course 0 --limit 3    # 只录前 3 节
    py -3 capture.py --course 0 --dwell 8    # 每节停 8 秒（视频长就停久点）

产物：
    capture/raw.jsonl     每行一条 {url, method, post_data, resp}
    capture/videos.json   每节的 videoId / duration / termId
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

from mooc.browser import Session
from mooc.config import Config
from mooc.selectors import SEL

ROOT = Path(__file__).resolve().parent
CAP = ROOT / "capture"
CAP.mkdir(exist_ok=True)

VIDEO_KEYS = ("videoId", "video_id", "contentId", "content_id")
SIG_KEYS = ("signature", "sign", "token")
DUR_KEYS = ("duration", "videoDuration", "totalTime", "total_time")


def log(msg: str = "") -> None:
    print(msg, flush=True)


def parse_form(text: str) -> dict:
    out = {}
    for part in (text or "").split("&"):
        if not part:
            continue
        if "=" in part:
            k, v = part.split("=", 1)
            out[k] = v
        else:
            out[part] = ""
    return out


def pick(d: dict, keys) -> tuple[str | None, object]:
    for k in keys:
        if k in d:
            return k, d[k]
    return None, None


def scrape_videos_from_dom(page) -> list[dict]:
    """从页面 JS 变量里捞 videoId（兜底手段）。"""
    try:
        blob = page.evaluate(
            "() => { try { return JSON.stringify(window.__INITIAL_STATE__ || {}) } "
            "catch(e) { return '{}' } }"
        )
        ids = set(re.findall(r'"videoId"\s*:\s*"?(\d{5,})', blob or ""))
        return [{"videoId": i} for i in sorted(ids)]
    except Exception:
        return []


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "config.yaml"))
    ap.add_argument("--course", type=int, default=0)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--dwell", type=float, default=5.0, help="每节停留秒数")
    a = ap.parse_args(argv)

    cfg = Config.load(a.config)
    courses = cfg.courses
    if a.course >= len(courses):
        log(f"[!] --course {a.course} 越界")
        return 2
    course = courses[a.course]

    raw = (CAP / "raw.jsonl").open("w", encoding="utf-8")
    videos: list[dict] = []
    seen_video: set[str] = set()

    with Session(cfg, log) as s:
        page = s.page

        def on_response(resp):
            url = resp.url
            if ".rpc" not in url:
                return
            req = resp.request
            try:
                body = req.post_data or ""
            except Exception:
                body = ""
            rec = {"url": url, "method": req.method, "post_data": body}
            try:
                rec["resp"] = resp.json()
            except Exception:
                try:
                    rec["resp_text"] = resp.text()[:600]
                except Exception:
                    rec["resp_text"] = ""
            raw.write(json.dumps(rec, ensure_ascii=False) + "\n")
            raw.flush()

            # 顺手把 videoId / signature / duration 抽出来
            form = parse_form(body)
            vk, vv = pick(form, VIDEO_KEYS)
            if vv and str(vv) not in seen_video and "token" in url.lower():
                rj = rec.get("resp") or {}
                res = rj.get("result") or rj
                sk, sv = pick(res if isinstance(res, dict) else {}, SIG_KEYS)
                dk, dv = pick(res if isinstance(res, dict) else {}, DUR_KEYS)
                if not dv:
                    dk, dv = pick(form, DUR_KEYS)
                seen_video.add(str(vv))
                videos.append({
                    "videoId": str(vv),
                    "signature": str(sv) if sv else "",
                    "duration": int(float(dv)) if dv else 0,
                    "token_url": url,
                })
                log(f"    + videoId={vv} duration={dv} sig={'有' if sv else '无'}")

        page.on("response", on_response)

        log(f"[i] 打开课程：{course.get('name')}")
        page.goto(course["term_url"], wait_until="domcontentloaded")
        page.wait_for_timeout(4000)

        # 章节定位
        items = None
        for sel in SEL["section_item"]:
            loc = page.locator(sel)
            if loc.count() >= 2:
                items = loc
                log(f"[i] 章节选择器命中：{sel}，共 {loc.count()} 项")
                break
        if items is None:
            log("[!] 找不到章节列表，先跑 run.py run --limit 1 让 driver 帮你定位")
            raw.close()
            return 3

        n = items.count() if a.limit is None else min(items.count(), a.limit)
        for i in range(n):
            try:
                it = items.nth(i)
                title = " ".join((it.inner_text() or "").split())[:40]
                it.scroll_into_view_if_needed(timeout=4000)
                it.click(timeout=6000)
                log(f"[{i + 1}/{n}] 打开：{title}")
                page.wait_for_timeout(int(a.dwell * 1000))
            except Exception as e:
                log(f"  [!] 第 {i} 节失败：{e}")

        if not videos:
            log("[i] 接口里没抽到 videoId，尝试从页面变量兜底")
            videos = scrape_videos_from_dom(page)

        s.save_state()

    raw.close()
    (CAP / "videos.json").write_text(
        json.dumps(videos, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    log(f"\n[i] 抓到 {len(videos)} 个视频 -> capture/videos.json")
    log(f"[i] 原始请求 -> capture/raw.jsonl")
    log("下一步：py -3 analyze.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
