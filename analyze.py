#!/usr/bin/env python
"""分析抓包：从 raw.jsonl 里剥离出可回放的请求模板 -> capture/session.json

用法：py -3 analyze.py
"""
from __future__ import annotations

import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
CAP = Path(os.environ.get("MOOC_CAP") or (ROOT / "capture"))

TOKEN_HINTS = ("getvideotoken", "videotoken", "getvideo")
RECORD_HINTS = ("addvideoplayrecord", "playrecord", "addlearn", "reportplay", "addvideo")
TERM_HINTS = ("getmocterm", "termdto", "getcourse")

VIDEO_KEYS = ("videoId", "video_id", "contentId", "content_id", "id")
SIG_KEYS = ("signature", "sign", "token")
TIME_KEYS = ("playingTime", "playTime", "learnTime", "duration", "time", "playtime")
DUR_KEYS = ("duration", "videoDuration", "totalTime")


def log(m: str = "") -> None:
    print(m, flush=True)


def form2dict(text: str) -> dict:
    out = {}
    for k, v in parse_qs(text or "", keep_blank_values=True).items():
        out[k] = v[0] if len(v) == 1 else v
    if not out and text:
        for part in text.split("&"):
            if "=" in part:
                k, v = part.split("=", 1)
                out[k] = v
    return out


def rpc_name(url: str) -> str:
    m = re.search(r"/([\w.]+\.rpc)", url)
    return m.group(1) if m else urlparse(url).path


def load_cookies() -> list[dict]:
    p = ROOT / "state" / "account.json"
    if not p.exists():
        log("[!] 没有 state/account.json，先跑 run.py login")
        return []
    data = json.loads(p.read_text(encoding="utf-8"))
    return data.get("cookies") or []


def main() -> int:
    raw = CAP / "raw.jsonl"
    if not raw.exists():
        log("[!] 没有 capture/raw.jsonl，先跑 py -3 capture.py --course 0")
        return 2

    groups: dict[str, list[dict]] = defaultdict(list)
    for line in raw.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except Exception:
            continue
        groups[rpc_name(rec["url"])].append(rec)

    log("\n=== 抓到的接口 ===")
    for name, recs in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        log(f"  {len(recs):4d}×  {name}")

    def find(hints) -> tuple[str, dict] | tuple[None, None]:
        for name, recs in groups.items():
            if any(h in name.lower() for h in hints):
                return name, recs[0]
        return None, None

    token_name, token_rec = find(TOKEN_HINTS)
    record_name, record_rec = find(RECORD_HINTS)
    term_name, term_rec = find(TERM_HINTS)

    log("\n=== 识别结果 ===")
    log(f"  取视频凭证：{token_name or '未找到'}")
    log(f"  上报播放记录：{record_name or '未找到'}")
    log(f"  课程结构：{term_name or '未找到'}")

    if not record_rec:
        log("\n[!] 没找到「上报播放记录」的请求。可能视频没真正开始播——"
            "capture 时把 --dwell 调大（比如 12），确保 video 已开始播放再退出。")
        return 3

    # csrfKey
    csrf = ""
    for rec in (token_rec, record_rec):
        if not rec:
            continue
        q = parse_qs(urlparse(rec["url"]).query)
        if "csrfKey" in q:
            csrf = q["csrfKey"][0]
            break
    log(f"  csrfKey：{csrf[:12]}…" if csrf else "  csrfKey：未在 URL 里发现")

    rec_fields = form2dict(record_rec["post_data"])
    tok_fields = form2dict(token_rec["post_data"]) if token_rec else {}

    log("\n=== 上报请求字段（这就是要回放的东西）===")
    for k, v in rec_fields.items():
        log(f"    {k} = {v}")

    # 字段语义猜测
    def guess(keys, fields):
        for k in keys:
            if k in fields:
                return k
        return None

    video_field = guess(VIDEO_KEYS, rec_fields)
    time_field = guess(TIME_KEYS, rec_fields)
    dur_field = guess(DUR_KEYS, rec_fields)
    sig_field = "signature" if "signature" in rec_fields else guess(SIG_KEYS, rec_fields)

    log("\n=== 字段映射（不对就手动改 capture/session.json）===")
    log(f"    videoId   -> {video_field}")
    log(f"    播放时长  -> {time_field}")
    log(f"    视频总长  -> {dur_field}")
    log(f"    signature -> {sig_field}")

    def path_of(rec) -> str:
        u = urlparse(rec["url"])
        p = u.path
        if "csrfKey" in parse_qs(u.query):
            p += "?csrfKey={csrf}"
        return p

    template = {
        "base_url": "https://www.icourse163.org",
        "csrf_key": csrf,
        "cookies": load_cookies(),
        "headers": {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                          "AppleWebKit/537.36 (KHTML, like Gecko) "
                          "Chrome/131.0.0.0 Safari/537.36",
            "Referer": "https://www.icourse163.org/",
            "Accept": "*/*",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "X-Requested-With": "XMLHttpRequest",
            "Origin": "https://www.icourse163.org",
        },
        "token": {
            "enabled": bool(token_rec),
            "path": path_of(token_rec) if token_rec else "",
            "fields": tok_fields,
            "video_field": guess(VIDEO_KEYS, tok_fields),
        },
        "record": {
            "path": path_of(record_rec),
            "fields": rec_fields,
            "video_field": video_field,
            "time_field": time_field,
            "duration_field": dur_field,
            "sig_field": sig_field,
        },
    }
    out = CAP / "session.json"
    out.write_text(json.dumps(template, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"\n[i] 模板已写入 {out}")
    log("[i] 先跑一遍空转验证：py -3 heartbeat.py --dry-run")
    return 0


if __name__ == "__main__":
    sys.exit(main())
