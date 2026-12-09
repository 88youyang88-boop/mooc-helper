r"""离线自检：不登录也能验证注入脚本、配置、状态、对账解析是否正常。

    py -3 tests\smoke_test.py
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mooc.config import Config, DEFAULTS, _deep_merge  # noqa: E402
from mooc.report import parse_stats  # noqa: E402
from mooc.state import State  # noqa: E402

HTML = """<!doctype html><meta charset="utf-8">
<title>fake player</title>
<body style="background:#111">
<video id="v" width="640" height="360" muted playsinline></video>
<button id="btn" style="position:absolute;top:10px;left:10px">继续学习</button>
<script>
  // 用一个空 src 让 <video> 存在但不会真的播放；只验证注入脚本的 DOM 逻辑
  window.__clicked = 0;
  document.getElementById('btn').addEventListener('click', () => window.__clicked++);
</script>
</body>"""


def check_config() -> None:
    data = _deep_merge(DEFAULTS, {"play": {"mode": "fast"}})
    cfg = Config(data)
    assert cfg.speed == 2.0, cfg.speed
    data2 = _deep_merge(DEFAULTS, {"play": {"mode": "turbo"}})
    assert Config(data2).speed == 8.0
    data3 = _deep_merge(DEFAULTS, {"play": {"speed": 1.5}})
    assert Config(data3).speed == 1.5
    print("[ok] config 倍速映射 safe/fast/turbo/显式 speed")


def check_state() -> None:
    with tempfile.TemporaryDirectory() as d:
        st = State(Path(d) / "progress.json")
        st.mark_finished("理解马克思", "1.1 导论")
        st.add_minutes("理解马克思", 12.5)
        st2 = State(Path(d) / "progress.json")
        assert st2.is_finished("理解马克思", "1.1 导论")
        assert st2.course_minutes("理解马克思") == 12.5
        assert st2.total_minutes() == 12.5
    print("[ok] state 断点与分钟累计可持久化")


def check_parse() -> None:
    text = "课时学习进度: 3/51 视频学习时长: 0分钟 视频观看个数: 1个 学习时长 8时48分"
    s = parse_stats(text)
    assert s["progress"] == "3/51", s
    assert s["minutes"] == 0
    assert s["count"] == 1
    assert s["total_minutes"] == 528
    text2 = "课时学习进度： 41/51\n视频学习时长： 136分钟\n视频观看个数： 22个"
    s2 = parse_stats(text2)
    assert s2["minutes"] == 136 and s2["progress"] == "41/51", s2
    print("[ok] report 解析（半角/全角冒号都吃）")


def check_inject() -> None:
    from playwright.sync_api import sync_playwright

    from mooc.browser import STEALTH_JS

    player_js = (ROOT / "inject" / "player.js").read_text(encoding="utf-8")
    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(headless=True, channel="chrome")
        except Exception:
            browser = pw.chromium.launch(headless=True)
        ctx = browser.new_context()
        ctx.add_init_script(STEALTH_JS)
        page = ctx.new_page()
        page.set_content(HTML)
        page.evaluate("window.__MOOC_CFG__ = {speed: 2.0, mute: true, keepAliveMs: 1000}")
        page.evaluate(player_js)
        page.wait_for_timeout(2600)
        st = page.evaluate("window.__moocStatusFn()")
        hidden = page.evaluate("[document.hidden, document.visibilityState, document.hasFocus()]")
        clicked = page.evaluate("window.__clicked")
        browser.close()

    assert st is not None, "注入脚本没挂上"
    assert st["found"] is True, f"没找到 video: {st}"
    assert hidden == [False, "visible", True], f"可见性伪装失败: {hidden}"
    assert clicked >= 1, f"弹窗按钮没被自动点: {clicked}"
    print(f"[ok] inject/player.js 找到 video、伪装可见、自动点掉弹窗（clicked={clicked}）")
    print(f"     status = {st}")


if __name__ == "__main__":
    check_config()
    check_state()
    check_parse()
    check_inject()
    print("\n全部自检通过。")
