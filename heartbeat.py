#!/usr/bin/env python
"""心跳回放：用抓包得到的模板，批量给服务端上报「我正在看」。

用法：
    py -3 heartbeat.py --dry-run                  # 只打印，不发请求
    py -3 heartbeat.py --profile honest            # 1:1 真实节奏（30s/次，最安全）
    py -3 heartbeat.py --profile fast              # 约 10 倍速
    py -3 heartbeat.py --profile turbo             # 约 60 倍速（先小剂量试）

    py -3 heartbeat.py --target-minutes 135 --only 0   # 只刷第 0 个视频到 135 分钟

节奏说明（一次上报报多少秒 / 真实等多久）：
    honest  60/45   平台看到的就是正常观看
    fast    60/6    服务端若只校验单次上限，可行
    turbo   60/1    只用来验证「服务端到底认不认」，别长期跑
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
from pathlib import Path

from mooc.api import RpcClient, RpcError, fill, refresh_time_fields
from mooc.config import Config

ROOT = Path(__file__).resolve().parent
CAP = Path(os.environ.get("MOOC_CAP") or (ROOT / "capture"))

PROFILES = {
    # name: (上报秒数, 间隔秒数, 抖动)
    "honest": (60, 45, 3),
    "fast": (60, 6, 1.5),
    "turbo": (60, 1, 0.5),
}


def log(m: str = "") -> None:
    print(m, flush=True)


def load_json(p: Path):
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def get_signature(cli: RpcClient, tpl: dict, video: dict, dry: bool) -> tuple[str, int]:
    t = tpl.get("token") or {}
    if not dry and t.get("enabled"):
        fields = dict(t.get("fields") or {})
        vf = t.get("video_field")
        if vf:
            fields[vf] = video["videoId"]
        fields = refresh_time_fields(fields)
        try:
            j = cli.post(t["path"], fields)
            res = j.get("result") if isinstance(j, dict) else None
            res = res if isinstance(res, dict) else (j if isinstance(j, dict) else {})
            sig = str(res.get("signature") or res.get("sign") or "")
            dur = int(float(res.get("duration") or 0))
            if sig or dur:
                return sig, dur
        except RpcError as e:
            log(f"  [!] 取凭证失败：{e}")
    return video.get("signature", ""), int(video.get("duration") or 0)


def report_once(cli: RpcClient, tpl: dict, video: dict, chunk: int,
                duration: int, sig: str, dry: bool) -> bool:
    r = tpl["record"]
    fields = dict(r["fields"])
    mapping = {}
    if r.get("video_field"):
        mapping[r["video_field"]] = video["videoId"]
    if r.get("time_field"):
        mapping[r["time_field"]] = chunk
    if r.get("duration_field") and duration:
        mapping[r["duration_field"]] = duration
    if r.get("sig_field") and sig:
        mapping[r["sig_field"]] = sig
    fields = fill(fields, mapping)
    fields = refresh_time_fields(fields)

    if dry:
        log(f"    [dry] POST {r['path']}  data={fields}")
        return True
    try:
        j = cli.post(r["path"], fields)
    except RpcError as e:
        log(f"    [x] 上报失败：{e}")
        return False
    ok = (j.get("code") in (None, 0, "0", 200)) if isinstance(j, dict) else True
    if not ok:
        log(f"    [x] 服务端拒绝：{str(j)[:160]}")
    return ok


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "config.yaml"))
    ap.add_argument("--profile", default="fast", choices=list(PROFILES))
    ap.add_argument("--target-minutes", type=float, default=None,
                    help="每个视频刷到多少分钟（默认取配置里的 per_course_min_hours）")
    ap.add_argument("--only", type=int, default=None, help="只刷第 N 个视频")
    ap.add_argument("--max-rounds", type=int, default=None, help="调试用：最多上报几轮")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)

    tpl = load_json(CAP / "session.json")
    videos = load_json(CAP / "videos.json")
    if not tpl:
        log("[!] 缺 capture/session.json，先跑 capture.py 再跑 analyze.py")
        return 2
    if not videos:
        log("[!] 缺 capture/videos.json，先跑 py -3 capture.py --course 0")
        return 2

    cfg = Config.load(a.config)
    target_min = a.target_minutes or float(cfg.targets["per_course_min_hours"]) * 60
    chunk, gap, jitter = PROFILES[a.profile]

    log(f"[i] 模板：{tpl['record']['path']}")
    log(f"[i] 节奏：{a.profile}  每次上报 {chunk}s，间隔 {gap}s")
    log(f"[i] 目标：每个视频 {target_min:.0f} 分钟，共 {len(videos)} 个视频")
    log(f"[i] 预计单视频轮数：{int(target_min * 60 / chunk)} 轮，"
        f"耗时约 {target_min * 60 / chunk * gap / 60:.0f} 分钟\n")

    cli = RpcClient(tpl, log)
    todo = videos if a.only is None else [videos[a.only]]
    grand = 0

    for vi, video in enumerate(todo):
        vid = video["videoId"]
        sig, duration = get_signature(cli, tpl, video, a.dry_run)
        log(f"[{vi + 1}/{len(todo)}] videoId={vid} duration={duration or '?'} "
            f"sig={'有' if sig else '无'}")
        if not duration:
            duration = chunk * 20  # 兜底，避免 duration=0 被服务端判非法
        acc = 0
        rounds = 0
        while acc < target_min * 60:
            if report_once(cli, tpl, video, min(chunk, int(target_min * 60 - acc)),
                           duration, sig, a.dry_run):
                acc += chunk
                rounds += 1
                grand += chunk
            if a.max_rounds and rounds >= a.max_rounds:
                break
            wait = gap + random.uniform(0, jitter)
            if a.dry_run:
                if rounds >= 3:
                    break
                continue
            time.sleep(wait)
            if rounds % 10 == 0:
                log(f"    已报 {acc // 60} 分钟 / {target_min:.0f} 分钟")
        log(f"  ✔ video {vi + 1} 上报完成：累计 {acc // 60} 分钟\n")

    log(f"[i] 本次共上报 {grand / 60:.1f} 分钟")
    log("[!] 平台数据隔天更新，明天用 run.py report 核对真实数值。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
