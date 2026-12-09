r"""协议层离线自检：用假的抓包数据跑通 analyze -> heartbeat 全链路。

    py -3 tests\test_pipeline.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable

RAW = [
    {
        "url": "https://www.icourse163.org/web/j/videoRpcBean.getVideoToken.rpc?csrfKey=TESTCSRF123",
        "method": "POST",
        "post_data": "videoId=111&termId=9&bizType=1",
        "resp": {"code": 0, "result": {"videoId": 111, "signature": "SIG_AAA",
                                       "duration": 900, "mp4SdUrl": "https://x/y.mp4"}},
    },
    {
        "url": "https://www.icourse163.org/web/j/videoRpcBean.addVideoPlayRecord.rpc?csrfKey=TESTCSRF123",
        "method": "POST",
        "post_data": "videoId=111&termId=9&duration=900&playingTime=30&signature=SIG_AAA&t=1700000000000",
        "resp": {"code": 0, "result": True},
    },
]

COOKIES = {"cookies": [{"name": "NTESSTUDYSI", "value": "fake",
                        "domain": ".icourse163.org", "path": "/"}]}


def run(args, cap, expect=0):
    env = dict(os.environ, MOOC_CAP=str(cap), PYTHONIOENCODING="utf-8")
    r = subprocess.run([PY, *args], cwd=str(ROOT), capture_output=True,
                       text=True, encoding="utf-8", errors="replace", env=env)
    out = (r.stdout or "") + (r.stderr or "")
    assert r.returncode == expect, f"{args} -> {r.returncode}\n{out}"
    return out


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        cap = Path(td)
        (cap / "raw.jsonl").write_text(
            "\n".join(json.dumps(x, ensure_ascii=False) for x in RAW), encoding="utf-8"
        )

        # analyze 需要 state/account.json 拿 cookie
        state = ROOT / "state"
        state.mkdir(exist_ok=True)
        acc = state / "account.json"
        backup = acc.read_text(encoding="utf-8") if acc.exists() else None
        acc.write_text(json.dumps(COOKIES), encoding="utf-8")
        try:
            out = run(["analyze.py"], cap)
        finally:
            if backup is None:
                acc.unlink(missing_ok=True)
            else:
                acc.write_text(backup, encoding="utf-8")

        assert "上报播放记录：videoRpcBean.addVideoPlayRecord.rpc" in out, out
        assert "取视频凭证：videoRpcBean.getVideoToken.rpc" in out, out
        assert "videoId   -> videoId" in out, out
        assert "播放时长  -> playingTime" in out, out
        assert "signature -> signature" in out, out
        print("[ok] analyze 正确识别 token / record / csrfKey / 字段映射")

        tpl = json.loads((cap / "session.json").read_text(encoding="utf-8"))
        assert tpl["csrf_key"] == "TESTCSRF123", tpl["csrf_key"]
        assert tpl["record"]["path"].endswith("addVideoPlayRecord.rpc?csrfKey={csrf}")
        assert tpl["record"]["time_field"] == "playingTime"
        assert tpl["record"]["sig_field"] == "signature"
        print("[ok] session.json 模板结构正确")

        (cap / "videos.json").write_text(json.dumps(
            [{"videoId": "111", "signature": "SIG_AAA", "duration": 900}],
            ensure_ascii=False), encoding="utf-8")

        out = run(["heartbeat.py", "--dry-run"], cap)
        assert "POST" in out and "addVideoPlayRecord" in out, out
        assert "playingTime" in out, out
        assert "videoId=111" in out or "'videoId': '111'" in out, out
        rounds = out.count("[dry]")
        assert rounds >= 1, out
        print(f"[ok] heartbeat dry-run 生成了 {rounds} 轮上报请求（未发网络）")
        print("\n协议层全链路自检通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
