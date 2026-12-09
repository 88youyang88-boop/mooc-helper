"""读取平台上的「学习时长」——课程播放页右上角那个弹窗的三个数字。

平台界面一直在改，所以这里做多层兜底，并会把失败现场打日志，方便一眼看出问题。
"""

from __future__ import annotations

import re
from typing import Any

CLICK_JS = """() => {
  const norm = s => (s || '').replace(/\\s+/g, '');
  // 优先点播放器头部那个操作按钮
  const btns = Array.from(document.querySelectorAll("button[class*='learn-header-action']"))
      .filter(b => norm(b.innerText).includes('学习时长'));
  if (btns.length) {
      try { btns[0].click(); return 1; } catch (e) {}
  }
  const all = Array.from(document.querySelectorAll('*'));
  const hits = all.filter(e => norm(e.innerText) === '学习时长');
  const vis = hits.filter(e => {
      const r = e.getBoundingClientRect();
      const st = getComputedStyle(e);
      return r.width > 0 && r.height > 0 && st.visibility !== 'hidden' && st.display !== 'none';
  });
  if (!vis.length) return 0;
  // 点最外层那个（带图标的 action 容器），更容易触发
  let t = vis[vis.length - 1];
  let n = 0;
  for (let i = 0; i < 3 && t; i++) { try { t.click(); n++; } catch (e) {} t = t.parentElement; }
  return n;
}"""

NUM_RE = {
    "video_minutes": r"视频学习时长[：:\s]*(\d+)\s*分",
    "progress": r"课时学习进度[：:\s]*(\d+)\s*/\s*(\d+)",
    "video_count": r"视频观看个数[：:\s]*(\d+)\s*个",
    "total_minutes": r"学习时长[：:\s]*(\d+)\s*时\s*(\d+)\s*分",
}


def parse(text: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    # 可能是「12分」「1小时2分」「125分钟」
    m = re.search(r"视频学习时长[：:\s]*([0-9]+\s*小时)?[：:\s]*([0-9]+)\s*分", text)
    if m:
        h = int(re.sub(r"\D", "", m.group(1))) if m.group(1) else 0
        out["video_minutes"] = h * 60 + int(m.group(2))
    else:
        m = re.search(NUM_RE["video_minutes"], text)
        if m:
            out["video_minutes"] = int(m.group(1))
    m = re.search(NUM_RE["progress"], text)
    if m:
        out["progress"] = f"{m.group(1)}/{m.group(2)}"
    m = re.search(NUM_RE["video_count"], text)
    if m:
        out["video_count"] = int(m.group(1))
    m = re.search(NUM_RE["total_minutes"], text)
    if m:
        out["total_minutes"] = int(m.group(1)) * 60 + int(m.group(2))
    return out


def find_stats_api(page) -> dict[str, Any]:
    """兜底：直接问页面里可能存在的统计接口。"""
    js = """async (args) => {
      const [url, body] = args;
      try {
        const r = await fetch(url, {method:'POST', credentials:'include',
          headers:{'Content-Type':'application/x-www-form-urlencoded; charset=UTF-8',
                   'X-Requested-With':'XMLHttpRequest'}, body: body || ''});
        return await r.text();
      } catch (e) { return '{"code":-1}'; }
    }"""
    return {"js": js}


def read_study(page, log=print, verbose: bool = True) -> dict[str, Any]:
    """点开「学习时长」并读出数字。读不到返回 {}。"""
    for attempt in range(2):
        try:
            page.keyboard.press("Escape")
            page.wait_for_timeout(400)
        except Exception:
            pass

        n = 0
        try:
            n = page.evaluate(CLICK_JS)
        except Exception as e:
            if verbose:
                log(f"[i] 点击脚本异常：{e}")
        if not n:
            # 有些版本要先把头部操作区 hover 出来
            for sel in ("[class*='learn-header']", "header", "[class*='header-action']"):
                try:
                    page.locator(sel).first.hover(timeout=2500)
                    page.wait_for_timeout(700)
                    n = page.evaluate(CLICK_JS)
                    if n:
                        break
                except Exception:
                    continue
        if verbose:
            log(f"[i] 点击「学习时长」命中 {n} 个节点")
        page.wait_for_timeout(2500)

        try:
            text = page.locator("body").inner_text()
        except Exception:
            text = ""
        got = parse(text)
        if got.get("video_minutes") is not None:
            try:
                page.keyboard.press("Escape")
            except Exception:
                pass
            return got

        if verbose:
            # 打点现场：看看页面上有没有"学习时长"相关文案
            idx = text.find("学习时长")
            if idx >= 0:
                log(f"[i] 页面含『学习时长』，附近文本："
                    f"{text[max(0, idx - 30):idx + 90]!r}")
            else:
                log("[i] 页面里根本没有『学习时长』字样，可能还停在课程详情页")
            log(f"[i] 当前 URL：{page.url[:90]}")
        page.wait_for_timeout(1000)
    return {}
