"""按课程名字在「我的课程」里找到课程，并拿到可以打开的学习页地址。

做法：打开个人中心 → 枚举课程卡片 → 按名字匹配 → 点开卡片抓新标签页地址 → 关掉。
卡片链接是 JS 绑定的（没有 href），所以只能点，不能读属性。
"""

from __future__ import annotations

import difflib
import re

from .urls import normalize_term_url
from typing import Any

from playwright.sync_api import Page

HOME_TPL = "https://www.icourse163.org/home.htm?userId={uid}#/home/course"
SEARCH_TPL = "https://www.icourse163.org/search.htm?search={kw}"
CARD_SEL = "a.j-course-card-box, a.j-course-card, .course-card a, a[class*='course-card']"


def norm(s: str) -> str:
    s = (s or "").strip().lower()
    return re.sub(r"[\s\-—_·、,，.。:：;；()（）\[\]【】《》\"'’“”!！?？]+", "", s)


def score(query: str, target: str) -> float:
    a, b = norm(query), norm(target)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    if b.startswith(a) or a.startswith(b):
        return 0.92
    if a in b or b in a:
        return 0.85
    return difflib.SequenceMatcher(None, a, b).ratio()


class Finder:
    def __init__(self, page: Page, log=print):
        self.page = page
        self.log = log
        self._cards: list[dict[str, Any]] = []

    def load_cards(self, uid: str) -> list[dict[str, Any]]:
        """打开个人中心，枚举课程卡片。课程名优先取封面图 alt。"""
        self.page.goto(HOME_TPL.format(uid=uid), wait_until="domcontentloaded")
        for _ in range(20):
            self.page.wait_for_timeout(1000)
            if self.page.locator(CARD_SEL).count():
                break
        js = """(sel) => {
            const cards = Array.from(document.querySelectorAll(sel));
            return cards.map((el, i) => {
                let name = '';
                const img = el.querySelector('img');
                if (img && img.alt) name = img.alt.trim();
                if (!name) {
                    const t = el.querySelector('.title');
                    if (t) name = (t.innerText || '').trim().split('\\n')[0];
                }
                if (!name) {
                    const txt = (el.innerText || '').trim().split('\\n')
                        .map(s => s.trim()).filter(Boolean);
                    name = txt[txt.length - 1] || '';
                }
                return {index: i, name: name};
            });
        }"""
        try:
            cards = self.page.evaluate(js, CARD_SEL)
        except Exception as e:
            self.log(f"[!] 枚举课程卡片失败：{e}")
            cards = []
        cards = [c for c in (cards or []) if c.get("name")]
        self._cards = cards
        self.log(f"[i] 个人中心里有 {len(cards)} 门课：" + "、".join(c["name"] for c in cards))
        return cards

    def _url_of_card(self, index: int) -> str:
        """点开卡片，抓新标签页的地址。"""
        ctx = self.page.context
        el = self.page.locator(CARD_SEL).nth(index)
        try:
            with ctx.expect_page(timeout=15000) as info:
                el.scroll_into_view_if_needed(timeout=4000)
                el.click(timeout=6000)
            np = info.value
            np.wait_for_load_state("domcontentloaded")
            url = np.url
            np.close()
            return url
        except Exception:
            # 没开新标签页，可能是在当前页跳转
            try:
                self.page.wait_for_timeout(2500)
                url = self.page.url
                self.page.go_back(wait_until="domcontentloaded")
                return url
            except Exception:
                return ""

    # ---------- 站内搜索 + 加入课程 ----------

    def search_course(self, name: str) -> str:
        """站内搜索课程名，返回课程详情页地址（找不到返回空串）。"""
        from urllib.parse import quote

        try:
            self.page.goto(SEARCH_TPL.format(kw=quote(name)),
                           wait_until="domcontentloaded")
            self.page.wait_for_timeout(6000)
        except Exception as e:
            self.log(f"[!] 打开搜索页失败：{e}")
            return ""

        ctx = self.page.context
        try:
            with ctx.expect_page(timeout=15000) as info:
                ok = self.page.evaluate(
                    """(kw) => {
                        const els = Array.from(document.querySelectorAll('div,li,a,section'))
                            .filter(e => (e.innerText||'').trim().startsWith(kw));
                        if (!els.length) return false;
                        const e = els.sort((a,b)=>a.innerText.length-b.innerText.length)[0];
                        e.click();
                        return true;
                    }""",
                    name,
                )
                if not ok:
                    return ""
            np = info.value
            np.wait_for_load_state("domcontentloaded")
            url = np.url
            np.close()
            self.log(f"[i] 搜索到课程页：{url}")
            return url
        except Exception:
            return ""

    def _accept_agreement(self) -> bool:
        """勾选「我已认真阅读并同意」并点确定。"""
        try:
            lab = self.page.get_by_text("我已认真阅读并同意", exact=False).first
            if lab.count() and lab.is_visible():
                lab.click(timeout=4000)
                self.page.wait_for_timeout(600)
                self.log("[i] 已勾选诚信协议")
        except Exception:
            pass
        try:
            cb = self.page.locator("input[type='checkbox']").last
            if cb.count():
                cb.check(force=True, timeout=3000)
                self.page.wait_for_timeout(500)
        except Exception:
            pass
        for label in ("确定", "同意并加入", "同意"):
            # 先用 JS 点最靠后的可见节点（弹窗里的那个），Playwright 的可见性判断会被遮罩挡住
            try:
                ok = self.page.evaluate(
                    """(label) => {
                        const norm = s => (s || '').replace(/\\s+/g, '');
                        const els = Array.from(document.querySelectorAll('button,div,span,a'))
                            .filter(e => norm(e.innerText) === label);
                        const vis = els.filter(e => {
                            const r = e.getBoundingClientRect();
                            return r.width > 0 && r.height > 0;
                        });
                        if (!vis.length) return false;
                        vis[vis.length - 1].click();
                        return true;
                    }""",
                    label,
                )
                if ok:
                    self.page.wait_for_timeout(4000)
                    self.log(f"[✓] 已点「{label}」提交加入")
                    return True
            except Exception:
                pass
            try:
                el = self.page.get_by_text(label, exact=True).first
                if el.count():
                    el.click(timeout=3000, force=True)
                    self.page.wait_for_timeout(4000)
                    self.log(f"[✓] 已点「{label}」提交加入")
                    return True
            except Exception:
                continue
        return False

    def enroll(self, course_url: str) -> str:
        """在课程页点「立即参加」，成功后进学习页，返回学习页地址。"""
        try:
            self.page.goto(course_url, wait_until="domcontentloaded")
            self.page.wait_for_timeout(5000)
        except Exception:
            return ""

        clicked = False
        for label in ("立即参加", "加入课程", "免费学习"):
            try:
                el = self.page.get_by_text(label, exact=True).first
                if el.count() and el.is_visible():
                    el.click(timeout=6000)
                    clicked = True
                    self.log(f"[i] 点了「{label}」")
                    break
            except Exception:
                continue
        if not clicked:
            self.log("[!] 没找到「立即参加」按钮（可能已加入，或未登录）")
        self.page.wait_for_timeout(3000)

        # 「立即参加」会先弹认证学习（付费）推广，里面有个「免费学习」才是真入口
        for label in ("免费学习", "免费加入", "继续免费学习"):
            try:
                el = self.page.get_by_text(label, exact=True).first
                if el.count() and el.is_visible():
                    el.click(timeout=5000)
                    self.log(f"[i] 在弹窗里点了「{label}」")
                    self.page.wait_for_timeout(3500)
                    break
            except Exception:
                continue

        # 接着会弹「在线学习诚信协议」，要勾选再点确定
        self._accept_agreement()

        # 确认弹窗
        for label in ("确定", "确认", "立即加入", "我知道了"):
            try:
                el = self.page.get_by_text(label, exact=True).first
                if el.count() and el.is_visible():
                    el.click(timeout=3000)
                    self.page.wait_for_timeout(2500)
                    break
            except Exception:
                continue

        # 加入成功后平台常常直接在当前页跳到学习页
        try:
            cur = self.page.url
            if "/mooc/learn/" in cur or "/learn/" in cur:
                url = cur.replace("/announce?", "/content?").split("&followMoocEntry")[0]
                self.log(f"[✓] 已加入并进入学习页：{url}")
                return url
        except Exception:
            pass

        # 进学习页
        ctx = self.page.context
        for label in ("开始学习", "继续学习", "进入学习", "去学习"):
            try:
                el = self.page.get_by_text(label, exact=False).first
                if not (el.count() and el.is_visible()):
                    continue
                try:
                    with ctx.expect_page(timeout=8000) as info:
                        el.click(timeout=5000)
                    np = info.value
                    np.wait_for_load_state("domcontentloaded")
                    url = np.url
                    np.close()
                except Exception:
                    self.page.wait_for_timeout(4000)
                    url = self.page.url
                url = normalize_term_url(url)
                if "learn" in url:
                    self.log(f"[✓] 已加入并拿到学习页：{url}")
                    return url
            except Exception:
                continue
        return ""

    def resolve(self, names: list[str], uid: str,
                threshold: float = 0.72, auto_enroll: bool = True) -> list[dict[str, Any]]:
        cards = self.load_cards(uid)
        out = []
        used: set[int] = set()
        for q in names:
            q = (q or "").strip()
            if not q:
                continue
            best, bs, bi = None, 0.0, -1
            for c in cards:
                if c["index"] in used:
                    continue
                s = score(q, c["name"])
                if s > bs:
                    best, bs, bi = c, s, c["index"]
            if best and bs >= threshold:
                url = self._url_of_card(bi)
                url = normalize_term_url(url)
                if url and ("learn" in url or "course" in url):
                    used.add(bi)
                    out.append({"query": q, "ok": True, "name": best["name"],
                                "term_url": url, "score": round(bs, 2)})
                    self.log(f"[✓] 「{q}」→ {best['name']}（{bs:.0%}）")
                    self.log(f"      {url}")
                    continue
                self.log(f"[!] 「{q}」匹配到 {best['name']} 但没拿到地址")
            near = best["name"] if best else "无"
            self.log(f"[!] 「{q}」不在我的课程里，最接近的是「{near}」（{bs:.0%}）")

            if auto_enroll:
                self.log(f"[i] 去站内搜索「{q}」并尝试加入…")
                curl = self.search_course(q)
                if curl:
                    lurl = self.enroll(curl)
                    if lurl:
                        out.append({"query": q, "ok": True, "name": q,
                                    "term_url": lurl, "score": 1.0,
                                    "enrolled": True})
                        self.log(f"[✓] 「{q}」已自动加入并定位到学习页")
                        continue
                    out.append({"query": q, "ok": False, "name": "", "term_url": "",
                                "score": 0.0, "near": near,
                                "course_url": curl})
                    self.log(f"[!] 「{q}」找到课程页但没能加入，请手动点一次「立即参加」：{curl}")
                    continue

            out.append({"query": q, "ok": False, "name": "", "term_url": "",
                        "score": round(bs, 2), "near": near})
            self.log(f"[!] 「{q}」没匹配到，最接近的是「{near}」（{bs:.0%}）")
        return out
