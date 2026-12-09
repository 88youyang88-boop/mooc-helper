from __future__ import annotations

import re
import time
from typing import Any

from playwright.sync_api import Frame, Locator, TimeoutError as PWTimeout

from .browser import Session
from .config import Config
from .selectors import SEL, first_present
from .state import State


def _fmt(sec: float) -> str:
    sec = max(0, int(sec))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


class Driver:
    def __init__(self, cfg: Config, session: Session, state: State, log=print,
                 on_event=None, should_stop=None):
        self.cfg = cfg
        self.s = session
        self.state = state
        self.log = log
        self.page = session.page
        self.on_event = on_event or (lambda e: None)
        self.should_stop = should_stop or (lambda: False)
        self.last_error = ""

    def _emit(self, **kw) -> None:
        try:
            self.on_event(kw)
        except Exception:
            pass

    # ================= 课程页 =================

    def is_logged_in(self) -> bool:
        loc = None
        try:
            loc = first_present(self.page, SEL["logged_in_marker"], 1200)
        except Exception:
            pass
        return loc is not None

    def open_course(self, course: dict) -> bool:
        url = (course.get("term_url") or "").strip()
        self.last_error = ""
        if not url or "REPLACE" in url:
            self.last_error = "bad-url"
            self.log(f"[!] 课程 {course.get('name')} 的 term_url 还没填，跳过")
            return False
        self.log(f"\n=== 打开课程：{course.get('name')} ===")
        self.page.goto(url, wait_until="domcontentloaded")
        self.page.wait_for_timeout(3000)

        # 未参加这门课时，平台会把 /learn/ 重定向到 /course/ 详情页
        if "/course/" in self.page.url and "/learn/" not in self.page.url:
            self.log("[i] 落在课程详情页，尝试进入学习…")
            for text in ("继续学习", "开始学习", "进入学习", "立即参加", "加入课程", "播放"):
                try:
                    btn = self.page.get_by_text(text, exact=False).first
                    if btn.count() and btn.is_visible():
                        btn.click(timeout=4000)
                        self.page.wait_for_timeout(4000)
                        self.log(f"[i] 已点击「{text}」→ {self.page.url}")
                        break
                except Exception:
                    continue

        if not self.is_logged_in():
            # 新界面 header 结构变了，这里只提示，不再拦截；登录由上层接口校验
            self.log("[i] 页面没识别到登录标记，继续尝试（登录状态已由接口确认）")
        self.expand_catalog()
        return True

    def expand_catalog(self) -> None:
        """左侧目录可能默认收起，点开。"""
        for text in ("目录", "课件", "章节"):
            try:
                loc = self.page.locator(f"text={text}").first
                if loc.count() and loc.is_visible():
                    loc.click(timeout=1500)
                    self.page.wait_for_timeout(500)
                    return
            except Exception:
                continue

    # ================= 章节枚举 =================

    def _section_locator(self) -> Locator | None:
        for key in ("section_item", "section_item_alt"):
            for sel in SEL[key]:
                try:
                    loc = self.page.locator(sel)
                    if loc.count() >= 2:
                        return loc
                except Exception:
                    continue
        return None

    def collect_sections(self) -> list[dict[str, Any]]:
        loc = self._section_locator()
        if loc is None:
            self.log("[!] 找不到章节列表。请用 Codex 打开页面核对 selectors.py 里的 section_item")
            return []
        out: list[dict[str, Any]] = []
        n = loc.count()
        for i in range(n):
            item = loc.nth(i)
            try:
                if not item.is_visible():
                    continue
            except Exception:
                continue
            try:
                raw = (item.inner_text() or "").strip()
            except Exception:
                raw = ""
            title = " ".join(raw.split())[:60] or f"section-{i}"
            out.append({"index": i, "title": title})
        self.log(f"[i] 枚举到 {len(out)} 个小节")
        return out

    # ================= 播放一节 =================

    def _video_frame(self, timeout: float = 45.0) -> Frame | None:
        end = time.time() + timeout
        while time.time() < end:
            for f in list(self.page.frames):
                try:
                    if f.query_selector("video"):
                        return f
                except Exception:
                    continue
            self.page.wait_for_timeout(1200)
        return None

    def _inject(self, frame: Frame) -> None:
        js = self.s.player_js()
        cfg_js = (
            f"window.__MOOC_CFG__ = {{speed: {self.cfg.speed}, mute: "
            f"{'true' if self.cfg.play.get('mute', True) else 'false'}, "
            f"keepAliveMs: {int(self.cfg.play.get('keep_alive_seconds', 45)) * 1000}}};"
        )
        frame.evaluate(cfg_js)
        frame.evaluate(js)

    def _status(self, frame: Frame) -> dict | None:
        try:
            return frame.evaluate(
                "() => (window.__moocStatusFn ? window.__moocStatusFn() : null)"
            )
        except Exception:
            return None

    def _dismiss_main_popups(self) -> None:
        for sel in SEL["popup_buttons"]:
            try:
                loc = self.page.locator(sel).first
                if loc.count() and loc.is_visible():
                    loc.click(timeout=800)
            except Exception:
                continue

    def play_section(self, course: dict, section: dict) -> dict[str, Any]:
        """播放单节，返回 {'ok','watched','reason'}。"""
        name = course.get("name", "?")
        title = section["title"]
        if self.cfg.play.get("skip_finished", True) and self.state.is_finished(name, title):
            self.log(f"  ↷ 跳过已完成：{title}")
            return {"ok": True, "watched": 0.0, "reason": "already"}

        max_sec = float(self.cfg.play.get("max_seconds_per_section", 3600))
        stall_timeout = float(self.cfg.play.get("stall_timeout", 120))

        for attempt in range(1, int(self.cfg.play.get("section_retry", 2)) + 2):
            loc = self._section_locator()
            if loc is None or section["index"] >= loc.count():
                return {"ok": False, "watched": 0.0, "reason": "section-missing"}
            try:
                item = loc.nth(section["index"])
                item.scroll_into_view_if_needed(timeout=5000)
                item.click(timeout=8000)
            except Exception as e:
                self.log(f"  [!] 点击小节失败：{e}")
                self.page.wait_for_timeout(1500)
                continue

            self.page.wait_for_timeout(2500)
            frame = self._video_frame()
            if frame is None:
                self.log(f"  [!] 该节没找到 video（可能是讨论/测验/文档）：{title}")
                # 非视频节直接标记跳过，避免死循环
                self.state.mark_finished(name, title)
                return {"ok": True, "watched": 0.0, "reason": "no-video"}

            self._inject(frame)
            self.log(f"  ▶ {title}  目标倍速 {self.cfg.speed}x")
            started = time.time()
            last_cur = -1.0
            last_change = time.time()
            last_report = 0.0

            while True:
                self.page.wait_for_timeout(2000)
                self._dismiss_main_popups()
                st = self._status(frame)
                if st is None:
                    # frame 被替换（页面切节/播放器重载）
                    self.log("  [i] 播放器 frame 失效，重新注入")
                    frame = self._video_frame(15)
                    if frame is None:
                        break
                    self._inject(frame)
                    continue

                cur, dur = st.get("current", 0.0), st.get("duration", 0.0)
                elapsed = time.time() - started

                if time.time() - last_report > 30:
                    pct = (cur / dur * 100) if dur else 0
                    self.log(
                        f"     {_fmt(elapsed)} 已挂 | 进度 {pct:5.1f}% "
                        f"({_fmt(cur)}/{_fmt(dur)}) | {st.get('rate')}x"
                    )
                    self._emit(type="section", course=name, section=title,
                               video_pct=round(pct, 1), elapsed=round(elapsed, 1),
                               minutes=round(self.state.course_minutes(name), 1))
                    last_report = time.time()
                    if self.should_stop():
                        self.log("  [i] 收到停止信号，中断本节")
                        self.state.add_minutes(name, elapsed / 60)
                        return {"ok": False, "watched": elapsed, "reason": "stopped"}

                if st.get("ended") or (dur and cur >= dur - 1.5):
                    mins = elapsed / 60
                    self.state.add_minutes(name, mins)
                    self.state.mark_finished(name, title)
                    self.log(f"  ✔ 完成 {title}（本节点实际耗时 {_fmt(elapsed)}）")
                    return {"ok": True, "watched": elapsed, "reason": "ended"}

                if cur != last_cur:
                    last_cur = cur
                    last_change = time.time()
                elif time.time() - last_change > stall_timeout:
                    self.log(f"  [!] 进度 {int(stall_timeout)}s 未推进，重载该节")
                    break

                if elapsed > max_sec:
                    self.log("  [!] 达到单节时长上限，强制结束")
                    self.state.add_minutes(name, elapsed / 60)
                    return {"ok": False, "watched": elapsed, "reason": "timeout"}

        return {"ok": False, "watched": 0.0, "reason": "retry-exhausted"}

    # ================= 新界面：一条道挂到底 =================

    def _enter_player(self, timeout: float = 45.0) -> bool:
        """课程详情页 → 点「继续学习」进播放器。已经在播放器就直接返回。"""
        if self._video_frame(3) is not None:
            return True
        for text in ("继续学习", "开始学习", "继续播放", "进入学习"):
            try:
                btn = self.page.get_by_text(text, exact=False).first
                if btn.count() and btn.is_visible():
                    self.log(f"[i] 点击「{text}」进入播放器")
                    btn.click(timeout=5000)
                    break
            except Exception:
                continue
        return self._video_frame(timeout) is not None

    def _enable_autoplay(self) -> None:
        """打开播放器的「自动播放下一视频」，让整门课自己往下走。"""
        try:
            btn = self.page.get_by_text("自动播放下一视频", exact=False).first
            if btn.count():
                cls = btn.get_attribute("class") or ""
                btn.click(timeout=4000)
                self.page.wait_for_timeout(800)
                self.log("[i] 已打开自动播放下一视频")
                return
        except Exception:
            pass
        try:
            self.page.evaluate(
                """() => {
                    const el = Array.from(document.querySelectorAll('button,div,span'))
                        .find(e => (e.innerText||'').includes('自动播放下一视频'));
                    if (el) el.click();
                }"""
            )
        except Exception:
            pass

    def watch_course(self, course: dict, target_minutes: float | None = None) -> dict[str, Any]:
        """打开课程 → 进播放器 → 开倍速 → 自动连播，直到本地累计分钟达标。"""
        name = course.get("name", "?")
        target = float(target_minutes or self.cfg.targets["per_course_min_hours"] * 60)

        if not self.open_course(course):
            return {"ok": False, "reason": self.last_error or "open-failed"}

        if not self._enter_player():
            self.log("[!] 没能进入播放器，可能课程还没开始或页面结构变了")
            return {"ok": False, "reason": "no-player"}

        self._enable_autoplay()
        frame = self._video_frame(20)
        if frame is None:
            return {"ok": False, "reason": "no-video"}
        self._inject(frame)
        self.log(f"[i] 开始挂：{name}，目标 {target:.0f} 分钟，倍速 {self.cfg.speed}x")

        already = self.state.course_minutes(name)
        if already >= target:
            self.log(f"[i] 本地已记 {already:.0f} 分钟，达标，跳过")
            return {"ok": True, "reason": "already"}

        started = time.time()
        last_report = 0.0
        stuck = 0
        while True:
            if self.should_stop():
                self.log("[i] 收到停止信号")
                break
            self.page.wait_for_timeout(3000)
            self._dismiss_main_popups()

            done_min = already + (time.time() - started) / 60.0
            if done_min >= target:
                self.log(f"[✓] {name} 达标：{done_min:.0f} / {target:.0f} 分钟")
                break

            st = self._status(frame)
            if st is None:
                stuck += 1
                if stuck % 3 == 0:
                    self.log("[i] 播放器重新加载，重新注入")
                    frame = self._video_frame(20)
                    if frame is not None:
                        self._inject(frame)
                continue

            if st.get("ended"):
                # 等自动连播；20 秒还没换下一个就手动推一下
                self.page.wait_for_timeout(8000)
                nf = self._video_frame(15)
                if nf is not None:
                    frame = nf
                    self._inject(frame)
                    continue
                self.log("[i] 这一段播完且没有自动跳转，尝试点下一节")
                try:
                    self.page.get_by_text("下一节", exact=False).first.click(timeout=3000)
                except Exception:
                    pass
                frame = self._video_frame(20) or frame
                continue

            if time.time() - last_report > 30:
                cur, dur = st.get("current", 0), st.get("duration", 0)
                pct = (cur / dur * 100) if dur else 0
                self.log(f"    {name} 已挂 {done_min:.0f}/{target:.0f} 分钟 | "
                         f"本段 {pct:4.0f}% | {st.get('rate')}x")
                self._emit(type="section", course=name,
                           section=f"{_fmt(cur)}/{_fmt(dur)}",
                           video_pct=round(pct, 1),
                           minutes=round(done_min, 1))
                last_report = time.time()

        spent = (time.time() - started) / 60.0
        self.state.add_minutes(name, spent)
        return {"ok": True, "reason": "done", "minutes": spent}

    # ================= 同课多开：按小节分片播放 =================

    VIDEO_LINK_JS = """() => Array.from(document.querySelectorAll("a[href*='/content/']"))
        .filter(a => (a.innerText || '').trim().startsWith('视频'))
        .map(a => a.getAttribute('href'))
        .filter((v, i, arr) => v && arr.indexOf(v) === i)"""

    VIDEO_ITEM_JS = """() => {
        const out = [];
        document.querySelectorAll("a[data-testid='course-outline-unit-link']").forEach(a => {
            const t = (a.innerText || '').trim().replace(/\\s+/g, ' ');
            if (!t.startsWith('视频')) return;
            const href = a.getAttribute('href') || '';
            const m = href.match(/\\/content\\/(\\d+)/);
            out.push({
                id: m ? m[1] : href,
                title: t.replace(/^视频\\s*/, '').slice(0, 50),
                url: href.startsWith('/') ? 'https://www.icourse163.org' + href : href
            });
        });
        // 去重
        const seen = new Set(), res = [];
        for (const x of out) { if (!seen.has(x.id)) { seen.add(x.id); res.push(x); } }
        return res;
    }"""

    EXPAND_JS = """() => {
        // 目录默认只展开第一章，其余章节内容根本不在 DOM 里，必须先逐个展开
        let n = 0;
        document.querySelectorAll('details:not([open])').forEach(d => {
            const s = d.querySelector('summary');
            if (s) { try { s.click(); n++; } catch (e) {} }
        });
        return n;
    }"""

    def _expand_outline(self, rounds: int = 5) -> None:
        """把所有折叠的章节展开，否则只能枚举到第一章的几节。"""
        for i in range(rounds):
            try:
                n = self.page.evaluate(self.EXPAND_JS)
            except Exception:
                return
            self.page.wait_for_timeout(1500)
            try:
                self.page.evaluate(
                    "() => { const s = document.querySelector(\"[class*='course-outline']\");"
                    " if (s) s.scrollTop = s.scrollHeight; }"
                )
            except Exception:
                pass
            self.page.wait_for_timeout(600)
            if not n:
                break

    def lessons(self) -> list[dict[str, Any]]:
        """枚举所有「视频」小节：{id, title, url}，按课程目录顺序。"""
        try:
            self.page.wait_for_timeout(2500)
            self._expand_outline()
            items = self.page.evaluate(self.VIDEO_ITEM_JS) or []
        except Exception as e:
            self.log(f"[!] 枚举小节失败：{e}")
            return []
        if not items:
            # 兜底一：所有指向 /content/ 的链接（老界面 / 不同模板）
            generic = """() => Array.from(document.querySelectorAll("a[href*='/content/']"))
                .map(a => ({href: a.getAttribute('href') || '',
                            t: (a.innerText || '').trim().replace(/\\s+/g, ' ')}))
                .filter(x => x.href.includes('/content/'))"""
            try:
                for it in (self.page.evaluate(generic) or []):
                    href = it["href"]
                    url = href if href.startswith("http") else "https://www.icourse163.org" + href
                    t = it.get("t", "")
                    if t and not t.startswith("视频"):
                        continue
                    mid = re.search(r"/content/(\d+)", url)
                    items.append({
                        "id": mid.group(1) if mid else url[-16:],
                        "title": t.replace("视频", "").strip()[:50] or "(未命名小节)",
                        "url": url,
                    })
            except Exception:
                pass
            # 去重
            seen, uniq = set(), []
            for it in items:
                if it["id"] in seen:
                    continue
                seen.add(it["id"])
                uniq.append(it)
            items = uniq
            if items:
                self.log(f"[i] 用兜底选择器枚举到 {len(items)} 节")
        self.log(f"[i] 枚举到 {len(items)} 个视频小节")
        return items

    def lesson_urls(self) -> list[str]:
        """枚举本课程所有「视频」小节的直链。"""
        try:
            self.page.wait_for_timeout(2000)
            hrefs = self.page.evaluate(self.VIDEO_LINK_JS) or []
        except Exception as e:
            self.log(f"[!] 枚举小节失败：{e}")
            return []
        out = []
        for h in hrefs:
            if h.startswith("/"):
                h = "https://www.icourse163.org" + h
            out.append(h)
        self.log(f"[i] 本课共 {len(out)} 个视频小节")
        return out

    def play_url_once(self, url: str, max_minutes: float = 90.0) -> float:
        """打开指定小节，播到结束（或超时），返回本次实际播放分钟数。"""
        started = time.time()
        try:
            self.page.goto(url, wait_until="domcontentloaded")
        except Exception as e:
            self.log(f"[!] 打开小节失败：{e}")
            return 0.0
        self.page.wait_for_timeout(3000)

        frame = self._video_frame(30)
        if frame is None:
            # 有些页要先点一下播放
            for text in ("继续学习", "开始学习", "播放"):
                try:
                    btn = self.page.get_by_text(text, exact=False).first
                    if btn.count() and btn.is_visible():
                        btn.click(timeout=4000)
                        break
                except Exception:
                    continue
            frame = self._video_frame(25)
        if frame is None:
            self.log(f"[!] 这一节没加载出播放器：{url[-40:]}")
            return 0.0

        self._inject(frame)
        # 按视频真实长度决定最多播多久，避免长课（>2h）被硬截断
        try:
            self.page.wait_for_timeout(1500)
            st0 = self._status(frame) or {}
            dur_s = float(st0.get("duration") or 0)
            if dur_s > 60:
                max_minutes = min(600.0, dur_s / 60.0 + 5.0)
        except Exception:
            pass
        last_report = 0.0
        stall = 0
        last_cur = -1.0
        while True:
            if self.should_stop():
                break
            self.page.wait_for_timeout(2000)
            self._dismiss_main_popups()
            st = self._status(frame)
            if st is None:
                stall += 1
                if stall % 5 == 0:
                    frame = self._video_frame(15)
                    if frame is not None:
                        self._inject(frame)
                continue
            cur, dur = st.get("current", 0), st.get("duration", 0)
            elapsed = time.time() - started
            if time.time() - last_report > 30:
                self._emit(type="section", course="", section=f"{_fmt(cur)}/{_fmt(dur)}",
                           video_pct=round(cur / dur * 100, 1) if dur else 0,
                           minutes=round(elapsed / 60, 1))
                last_report = time.time()
            if st.get("ended") or (dur and cur >= dur - 1.5):
                break
            if cur != last_cur:
                last_cur = cur
            if elapsed > max_minutes * 60:
                break
        return (time.time() - started) / 60.0

    # ================= 整门课 =================

    def run_course(self, course: dict, limit_sections: int | None = None,
                   target_minutes: float | None = None) -> dict[str, Any]:
        name = course.get("name", "?")
        if not self.open_course(course):
            return {"ok": False, "sections": 0, "reason": self.last_error or "open-failed"}

        sections = self.collect_sections()
        if limit_sections:
            sections = sections[:limit_sections]

        done = 0
        for sec in sections:
            if self.should_stop():
                self.log("  [i] 收到停止信号，结束当前课程")
                break
            if target_minutes and self.state.course_minutes(name) >= target_minutes:
                self.log(f"  [i] {name} 已达目标 {target_minutes:.0f} 分钟，切下一门")
                break
            res = self.play_section(course, sec)
            if res["ok"]:
                done += 1
            else:
                self.log(f"  [x] {sec['title']} 未完成（{res['reason']}）")
        self.log(
            f"=== {course.get('name')} 结束：{done}/{len(sections)} 节，"
            f"本地累计 {self.state.course_minutes(course.get('name', '')):.0f} 分钟 ==="
        )
        return {"ok": True, "sections": len(sections), "done": done}
