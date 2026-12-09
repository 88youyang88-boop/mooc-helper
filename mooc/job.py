"""任务管理：把 login / discover / run / report 四种操作放到**同一个工作线程**里串行跑。

为什么必须同一个线程：Playwright 的 sync API 绑定创建它的线程，
跨线程复用同一个浏览器会报 "Playwright connection closed"。
所以这里用一条常驻工作线程 + 队列，任务排队执行，浏览器随用随开随关。
"""

from __future__ import annotations

import json
import queue
import re
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any

from .browser import Session
from .config import DEFAULTS, Config, _deep_merge
from .driver import Driver
from .finder import Finder
from .report import Reporter
from .stat import read_study
from .urls import normalize_term_url
from .state import State

from .paths import app_dir

ROOT = app_dir()

# 在页面里发请求：cookie 自动带上，还需要 csrfKey（否则报「非法跨域请求」）
AUTH_JS = """async (args) => {
  const [url, body] = args;
  try {
    const r = await fetch(url, {
      method: 'POST',
      credentials: 'include',
      headers: {'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
                'X-Requested-With': 'XMLHttpRequest'},
      body: body || ''
    });
    return await r.text();
  } catch (e) { return '{"code":-1,"message":"' + e + '"}'; }
}"""


def build_config(payload: dict[str, Any]) -> Config:
    """把前端的 JSON 配置转成 Config 对象。"""
    s = payload.get("settings") or {}
    courses = []
    for c in payload.get("courses") or []:
        url = (c.get("term_url") or "").strip()
        name = (c.get("name") or "").strip()
        if not url and not name:
            continue
        courses.append({
            "name": name or "未命名课程",
            "term_url": normalize_term_url(url),
            "target_minutes": float(c.get("target_minutes") or 0) or None,
        })

    speed = s.get("speed")
    data = {
        "account": {
            "storage_state": "state/account.json",
            "headless": bool(s.get("headless", True)),
        },
        "play": {
            "mode": s.get("mode", "fast"),
            "speed": float(speed) if speed else None,
            "mute": bool(s.get("mute", True)),
            "keep_alive_seconds": int(s.get("keep_alive_seconds", 45)),
            "stall_timeout": int(s.get("stall_timeout", 120)),
            "max_seconds_per_section": int(s.get("max_seconds_per_section", 3600)),
            "section_retry": int(s.get("section_retry", 2)),
            "skip_finished": bool(s.get("skip_finished", True)),
            "parallel": int(s.get("parallel", 1)),
        },
        "targets": {
            "total_hours": float(s.get("total_hours", 11.5)),
            "per_course_min_hours": float(s.get("per_course_minutes", 0)) / 60.0,
        },
        "courses": courses,
    }
    return Config(_deep_merge(DEFAULTS, data))


class Job:
    """任务排队 + 状态快照。所有浏览器操作都在同一条工作线程里执行。"""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self._q: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._csrf = ""
        self._auth_url = "https://www.icourse163.org"
        self.reset()
        self._load_last_server()
        self._worker = threading.Thread(target=self._loop, daemon=True, name="job-worker")
        self._worker.start()

    # ---------- 上次同步到的平台读数 ----------
    def _load_last_server(self) -> None:
        """把上次「同步平台学习时长」读到的数字先摆到界面上，不用重开就看得见。"""
        try:
            st = State(ROOT / "state" / "progress.json")
            srv = st.data.get("server") or {}
            with self.lock:
                for name, v in srv.items():
                    pr = self.progress.setdefault(name, {})
                    pr["server"] = int(v.get("minutes", 0))
                    pr.setdefault("minutes", 0)
                    pr.setdefault("target", 0)
                self.live_total = float(st.server_total())
        except Exception:
            pass

    # ---------- 状态 ----------
    def reset(self) -> None:
        self.status = "idle"          # idle / running / done / error / stopping
        self.task = ""
        self.message = ""
        self.error = ""
        self.logs: list[dict[str, Any]] = []
        self.progress: dict[str, dict[str, Any]] = {}
        self.courses: list[dict[str, Any]] = []
        self.current = ""
        self.live_total = 0.0
        self.goal_minutes = 0.0
        self.started_at = 0.0
        self.result: dict[str, Any] = {}

    # ---------- 日志 ----------
    def log(self, msg: str = "") -> None:
        line = {"t": time.strftime("%H:%M:%S"), "m": str(msg)}
        with self.lock:
            self.logs.append(line)
            if len(self.logs) > 1500:
                del self.logs[: len(self.logs) - 1500]
        s = f"[{line['t']}] {msg}"
        try:
            print(s, flush=True)
        except UnicodeEncodeError:
            enc = getattr(sys.stdout, "encoding", "") or "utf-8"
            print(s.encode(enc, "replace").decode(enc, "replace"), flush=True)

    def on_event(self, ev: dict[str, Any]) -> None:
        with self.lock:
            if ev.get("type") == "section":
                name = ev.get("course", "")
                p = self.progress.setdefault(name, {})
                p.update({
                    "section": ev.get("section", ""),
                    "video_pct": ev.get("video_pct", 0),
                    "minutes": ev.get("minutes", 0),
                })
                self.current = f"{name} · {ev.get('section', '')}"

    # ---------- 快照 ----------
    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "status": self.status,
                "task": self.task,
                "message": self.message,
                "error": self.error,
                "current": self.current,
                "logs": self.logs[-400:],
                "progress": self.progress,
                "courses": self.courses,
                "elapsed": round(time.time() - self.started_at, 1) if self.started_at else 0,
                "live_total": round(self.live_total, 1),
                "goal_minutes": round(self.goal_minutes, 1),
                "result": self.result,
            }

    # ---------- 控制 ----------
    def busy(self) -> bool:
        return self.status in ("running", "stopping")

    def stop(self) -> None:
        self._stop.set()
        with self.lock:
            if self.status == "running":
                self.status = "stopping"
        self.log("[i] 已发送停止信号，等当前动作收尾…")

    def launch(self, task: str, payload: dict[str, Any]) -> tuple[bool, str]:
        if self.busy():
            return False, "已有任务在运行，先停止它"
        self._stop.clear()
        with self.lock:
            self.logs = []
            self.progress = {}
            self.error = ""
            self.result = {}
            self.status = "running"
            self.task = task
            self.started_at = time.time()
            self.current = ""
            self.message = ""
        self._q.put((task, payload))
        return True, ""

    def _loop(self) -> None:
        while True:
            task, payload = self._q.get()
            try:
                self._wrap(task, payload)
            finally:
                self._q.task_done()

    def _wrap(self, task: str, payload: dict[str, Any]) -> None:
        try:
            fn = {"login": self._login, "discover": self._discover,
                  "run": self._run, "report": self._report, "sync": self._sync}[task]
            fn(payload)
            with self.lock:
                if self.status != "error":
                    self.status = "done"
        except Exception as e:  # noqa: BLE001
            with self.lock:
                self.status = "error"
                self.error = f"{type(e).__name__}: {e}"
            self.log(f"[x] 任务失败：{e}")
            traceback.print_exc()

    # ================= 登录态 =================
    def _grab_csrf(self, req) -> None:
        if self._csrf or ".rpc" not in req.url:
            return
        m = re.search(r"csrfKey=([^&]+)", req.url)
        if m:
            self._csrf = m.group(1)

    def _probe_user(self, page, verbose: bool = False) -> dict[str, Any] | None:
        """在当前页面里问接口「我是谁」：真登录了才返回用户信息。"""
        if not self._csrf:
            if verbose:
                self.log("[i] 没抓到 csrfKey，无法查询登录状态")
            return None
        try:
            txt = page.evaluate(
                AUTH_JS,
                [f"{self._auth_url}/web/j/memberBean.getUserInfoWithCreate.rpc"
                 f"?csrfKey={self._csrf}", ""],
            )
            js = json.loads(txt)
            res = js.get("result")
            if verbose and not res:
                self.log(f"[i] 登录探测返回：{txt[:160]}")
            return res if isinstance(res, dict) and res else None
        except Exception as e:
            if verbose:
                self.log(f"[i] 登录探测异常：{e}")
            return None

    def _require_user(self, s) -> dict[str, Any]:
        page = s.page
        page.on("request", self._grab_csrf)
        try:
            page.goto(f"{self._auth_url}/", wait_until="domcontentloaded")
        except Exception:
            pass
        self.log("[i] 正在核对登录状态…")
        deadline = time.time() + 20
        while time.time() < deadline and not self._csrf:
            try:
                page.wait_for_timeout(800)
            except Exception:
                break
        user = self._probe_user(page, verbose=True)
        if not user:
            raise RuntimeError(
                "登录已失效：接口返回未登录。请点「① 登录」重新登录一次"
            )
        self.log(f"[i] 登录状态正常：{user.get('nickName') or user.get('nickname') or ''}")
        try:
            # 平台会在会话中轮换 cookie，把最新的存回去，避免下次启动用到过期的
            s.save_state()
        except Exception:
            pass
        return user

    # ================= 具体任务 =================

    def _login(self, payload: dict[str, Any]) -> None:
        cfg = build_config(payload)
        self._auth_url = cfg.base_url
        self._csrf = ""
        cfg.account["headless"] = False  # 登录必须看得见
        self.message = "请在弹出的浏览器里完成登录"
        self.log("[i] 已打开登录页，请在浏览器里扫码或输入账号密码")

        with Session(cfg, self.log, use_state=False) as s:
            page = s.page
            page.on("request", self._grab_csrf)
            page.goto(f"{cfg.base_url}/member/login.htm", wait_until="domcontentloaded")

            started = time.time()
            deadline = started + 300
            user = None
            while time.time() < deadline:
                if self._stop.is_set():
                    self.log("[i] 已取消登录")
                    return
                try:
                    page.wait_for_timeout(2000)
                except Exception:
                    raise RuntimeError("浏览器被关掉了。请重新点「① 登录」") from None
                if time.time() - started < 4:
                    continue
                user = self._probe_user(page)
                if user:
                    break
                waited = int(time.time() - started)
                if waited % 20 < 2:
                    self.log(f"[i] 还没登录成功，继续等待…（已等 {waited}s）")

            if not user:
                raise TimeoutError("等了 5 分钟没检测到登录成功，请重试")

            nick = user.get("nickName") or user.get("nickname") or user.get("userName") or ""
            uid = user.get("id") or user.get("userId") or user.get("uid") or ""
            s.save_state()
            self.log(f"[✓] 登录成功：{nick}（userId={uid}），会话已保存")
            self.log("[✓] 浏览器 2 秒后自动关闭，接着点「② 按名字自动找课」")
            self.message = "登录成功"
            self.result = {"logged_in": True, "nick": nick, "userId": uid}
            try:
                page.wait_for_timeout(2000)
            except Exception:
                pass

    def _discover(self, payload: dict[str, Any]) -> None:
        cfg = build_config(payload)
        names = [(c.get("name") or "").strip() for c in (payload.get("courses") or [])]
        names = [n for n in names if n]
        if not names:
            raise ValueError("课程表里还没有课程名，先填名字再点「按名字找课」")

        self.message = f"正在按名字查找 {len(names)} 门课程…"
        self.log(f"[i] 按名字查找：{'、'.join(names)}")
        with Session(cfg, self.log) as s:
            user = self._require_user(s)
            uid = str(user.get("id") or user.get("userId") or user.get("uid") or "")
            self._uid = uid
            res = Finder(s.page, self.log).resolve(names, uid=uid)

        ok = [r for r in res if r["ok"]]
        self.result = {"matches": res}
        self.courses = [{"name": r["name"], "term_url": r["term_url"]} for r in ok]
        self.message = f"{len(ok)}/{len(res)} 门已定位"
        self.log(f"[✓] {len(ok)}/{len(res)} 门已定位")
        if not ok:
            near = "；".join(f"{r['query']}→{r.get('near')}" for r in res[:5])
            raise RuntimeError(f"一门都没匹配上。最接近的：{near}")

    def _run(self, payload: dict[str, Any]) -> None:
        cfg = build_config(payload)
        if not cfg.courses:
            raise ValueError("还没有添加课程，请先填课程名")

        state = State(cfg.state_dir / "progress.json")
        total_target = float(cfg.targets["total_hours"]) * 60
        self.message = "正在启动浏览器…"

        with Session(cfg, self.log) as s:
            user = self._require_user(s)
            uid = str(user.get("id") or user.get("userId") or user.get("uid") or "")
            self._uid = uid

            missing = [c for c in cfg.courses if not c.get("term_url")]
            if missing:
                self.message = "正在按名字定位课程…"
                self.log(f"[i] {len(missing)} 门课只有名字，先自动定位（找不到会去站内搜索并加入）")
                try:
                    res = Finder(s.page, self.log).resolve(
                        [c["name"] for c in missing], uid=uid
                    )
                    got = {r["query"]: r["term_url"] for r in res if r["ok"]}
                    for c in cfg.courses:
                        if not c.get("term_url") and c["name"] in got:
                            c["term_url"] = got[c["name"]]
                except Exception as e:  # noqa: BLE001
                    self.log(f"[!] 自动定位失败：{e}")

            ready = [c for c in cfg.courses if c.get("term_url")]
            if not ready:
                raise RuntimeError("没有可挂的课程：课程名要跟平台上完全一致")
            cfg.raw["courses"] = ready

            # 每门课各自的目标（老师按课程分别要求时用这个）；都没填才看合计
            caps = {c["name"]: float(c.get("target_minutes") or 0) for c in ready}
            if any(v > 0 for v in caps.values()):
                total_target = sum(v for v in caps.values() if v > 0)
                self.log("[i] 按每门课各自的目标挂：")
                for name, cap in caps.items():
                    self.log(f"    · {name}：{cap:.0f} 分钟" if cap > 0 else f"    · {name}：不设目标")
                self.log(f"[i] 合计目标 {total_target:.0f} 分钟")
            if len(ready) < len(cfg.courses):
                self.log(f"[i] {len(cfg.courses) - len(ready)} 门没定位到，先挂能挂的")

            with self.lock:
                self.progress = {
                    c["name"]: {"minutes": state.course_minutes(c["name"]),
                                "target": round(float(c.get("target_minutes") or 0), 1),
                                "section": "", "video_pct": 0}
                    for c in ready
                }
            self.log(f"[i] 总目标 {total_target:.0f} 分钟（{total_target / 60:.1f} 小时），"
                     f"不要求每门平均")

            self.goal_minutes = float(total_target)
            parallel = max(1, int(cfg.play.get("parallel", 1)))
            if parallel > 1:
                self.log(f"[i] 并行挂课：{parallel} 个窗口，共享所有课程的所有小节")
                self._run_parallel_all(cfg, s, ready, state, total_target, parallel)
            else:
                self.log("[i] 单线程挂课，一门挂完再下一门")
                drv = Driver(cfg, s, state, self.log,
                             on_event=self.on_event,
                             should_stop=self._stop.is_set)
                for idx, course in enumerate(ready, 1):
                    if self._stop.is_set():
                        self.log("[i] 已停止")
                        break
                    if state.total_minutes() >= total_target:
                        self.log("[✓] 总量已达标，后面的课不再挂")
                        break
                    self.message = f"({idx}/{len(ready)}) {course['name']}"
                    self.log(f"\n=== ({idx}/{len(ready)}) {course['name']} ===")
                    cap = float(course.get("target_minutes") or 0)
                    need = total_target - state.total_minutes()
                    target = min(cap, need) if cap > 0 else need
                    if target <= 0:
                        continue
                    r = drv.watch_course(course, target_minutes=target)
                    if r.get("reason") == "not-logged-in":
                        raise RuntimeError("未登录：先点「① 登录」再开始挂课")
                    with self.lock:
                        p = self.progress.setdefault(course["name"], {})
                        p["minutes"] = round(state.course_minutes(course["name"]), 1)

    def _run_parallel_all(self, cfg, s, courses, state,
                          total_target: float, n: int) -> None:
        """所有课程的小节放进一个任务池，开 N 个标签页（同一个浏览器会话）同时挂。

        用标签页而不是多个浏览器：同一个 context 共享 cookie，
        不会因为新开浏览器导致登录态被轮换掉；也不需要多线程，一个循环轮询所有标签页。
        """
        n = max(1, min(int(n), 12))  # 保险：无论外部传什么，标签页最多 12 个
        tasks: list[dict[str, Any]] = []
        for c in courses:
            if self._stop.is_set():
                break
            self.message = f"正在枚举 {c['name']} 的小节…"
            if not s.page.is_closed():
                if not self._open_course(s.page, c):
                    self.log(f"[!] 打不开 {c['name']}，跳过")
                    continue
                d = Driver(cfg, s, state, self.log, should_stop=self._stop.is_set)
                items = d.lessons()
                if not items:
                    # 少数课程目录要先进播放器才渲染出来
                    self.log(f"[i] {c['name']} 目录没枚举到，尝试进入播放页后再枚举")
                    for label in ("继续学习", "开始学习", "继续播放"):
                        try:
                            btn = s.page.get_by_text(label, exact=False).first
                            if btn.count() and btn.is_visible():
                                btn.click(timeout=5000)
                                s.page.wait_for_timeout(6000)
                                break
                        except Exception:
                            continue
                    items = d.lessons()
                if not items:
                    # 学期变了 / 旧链接失效：按课程名重新定位一次
                    self.log(f"[i] {c['name']} 还是 0 节，按课程名重新定位一次")
                    try:
                        res = Finder(s.page, self.log).resolve(
                            [c["name"]], uid=getattr(self, "_uid", "")
                        )
                        got = next((r for r in res if r["ok"]), None)
                        if got and got["term_url"] != c["term_url"]:
                            c["term_url"] = got["term_url"]
                            self.log(f"[i] 换成新地址：{got['term_url']}")
                            if self._open_course(s.page, c):
                                items = d.lessons()
                    except Exception as e:  # noqa: BLE001
                        self.log(f"[!] 重新定位失败：{e}")
            else:
                items = []
            for it in items:
                tasks.append({
                    "course": c["name"],
                    "cap": float(c.get("target_minutes") or 0),
                    "id": it["id"],
                    "title": it.get("title", ""),
                    "url": it["url"],
                })
            self.log(f"[i] {c['name']}：{len(items)} 节")

        if not tasks:
            raise RuntimeError("没有枚举到任何视频小节，课程可能还没开课")

        def interleave(items):
            groups: dict[str, list] = {}
            order = []
            for it in items:
                if it["course"] not in groups:
                    groups[it["course"]] = []
                    order.append(it["course"])
                groups[it["course"]].append(it)
            out = []
            i = 0
            while True:
                added = False
                for name in order:
                    if i < len(groups[name]):
                        out.append(groups[name][i])
                        added = True
                if not added:
                    break
                i += 1
            return out

        fresh = [t for t in tasks if not state.lesson_done(t["course"], t["id"])]
        old = [t for t in tasks if state.lesson_done(t["course"], t["id"])]
        q: queue.Queue = queue.Queue()
        for t in interleave(fresh) + interleave(old):
            q.put(t)

        # 每门课一共多少节，给界面用
        totals: dict[str, int] = {}
        for t in tasks:
            totals[t["course"]] = totals.get(t["course"], 0) + 1
        with self.lock:
            for name, cnt in totals.items():
                pr = self.progress.setdefault(name, {})
                pr["lessons_total"] = cnt
                pr["lessons_done"] = int(pr.get("lessons_done") or 0)

        self.log(f"[i] 共 {len(tasks)} 节：未看过 {len(fresh)} 节，已看过 {len(old)} 节")
        self.log(f"[i] 开 {n} 个标签页并行；队列按课程轮流排，前几个标签页会分别落在不同课程上")
        if not fresh and old:
            self.log("[!] 所有小节都看过了，总时长还没够 → 开始重播")

        player_js = Session.player_js()
        mute = "true" if cfg.play.get("mute", True) else "false"
        cfg_js = (f"window.__MOOC_CFG__ = {{speed: {cfg.speed}, mute: {mute}, "
                  f"keepAliveMs: {int(cfg.play.get('keep_alive_seconds', 45)) * 1000}}};")

        tabs = []
        for k in range(n):
            try:
                pg = s.ctx.new_page()
            except Exception as e:
                self.log(f"[!] 第 {k + 1} 个标签页创建失败：{e}")
                continue
            tabs.append({"k": k + 1, "page": pg, "frame": None, "task": None,
                         "start": 0.0})
        if not tabs:
            raise RuntimeError("创建标签页失败")
        self.log(f"[i] 已开 {len(tabs)} 个标签页")

        def attach(tab) -> bool:
            pg = tab["page"]
            fr = None
            for _ in range(8):
                try:
                    for f in pg.frames:
                        try:
                            if f.query_selector("video"):
                                fr = f
                                break
                        except Exception:
                            pass
                except Exception:
                    pass
                if fr:
                    break
                try:
                    pg.wait_for_timeout(1000)
                except Exception:
                    return False
            if not fr:
                tab["frame"] = None
                return False
            try:
                fr.evaluate(cfg_js)
                fr.evaluate(player_js)
            except Exception:
                return False
            tab["frame"] = fr
            return True

        def status(tab):
            fr = tab.get("frame")
            if fr is None:
                return None
            try:
                return fr.evaluate("() => (window.__moocStatusFn ? window.__moocStatusFn() : null)")
            except Exception:
                tab["frame"] = None
                return None

        def start_next(tab) -> bool:
            try:
                t = q.get_nowait()
            except queue.Empty:
                tab["task"] = None
                return False
            if t["cap"] > 0 and state.course_minutes(t["course"]) >= t["cap"]:
                return start_next(tab)
            pg = tab["page"]
            try:
                pg.goto(t["url"], wait_until="domcontentloaded")
                pg.wait_for_timeout(2000)
            except Exception as e:
                self.log(f"[标签{tab['k']}] 打开失败：{e}")
                return start_next(tab)
            if not attach(tab):
                self.log(f"[标签{tab['k']}] 有点慢，稍后重试：{t['title']}")
                tab["task"] = t
                tab["start"] = time.time()
                return True
            tab["task"] = t
            tab["start"] = time.time()
            if state.lesson_done(t["course"], t["id"]):
                self.log(f"[标签{tab['k']}] ▷ {t['course']} · {t['title']}（重播）")
            else:
                self.log(f"[标签{tab['k']}] ▶ {t['course']} · {t['title']}")
            return True

        def finish(tab) -> None:
            t = tab.get("task")
            if not t:
                return
            mins = (time.time() - tab["start"]) / 60.0
            if mins >= 0.3:
                state.add_minutes(t["course"], mins)
                state.mark_lesson(t["course"], t["id"])
                with self.lock:
                    pr = self.progress.setdefault(t["course"], {})
                    pr["minutes"] = round(state.course_minutes(t["course"]), 1)
                    pr["section"] = t["title"]
                    pr["lessons_done"] = int(pr.get("lessons_done") or 0) + 1
                self.log(f"[标签{tab['k']}] ✔ +{mins:.0f} 分钟 | {t['course']} "
                         f"{state.course_minutes(t['course']):.0f} 分钟 | "
                         f"总 {state.total_minutes():.0f}/{total_target:.0f}")
            tab["task"] = None
            tab["frame"] = None

        for tab in tabs:
            start_next(tab)
            time.sleep(1.5)

        rounds = 0
        while not self._stop.is_set():
            if state.total_minutes() >= total_target:
                self.log("[✓] 总量已达标，收工")
                break
            active = 0
            for tab in tabs:
                t = tab.get("task")
                if t is None:
                    if start_next(tab):
                        active += 1
                    continue
                active += 1
                st = status(tab)
                if st is None:
                    tab["last"] = "无画面"
                    attach(tab)
                    continue
                cur, dur = st.get("current", 0), st.get("duration", 0)
                tab["last"] = f"{int(cur)}/{int(dur)}s"
                elapsed = (time.time() - tab["start"]) / 60.0
                with self.lock:
                    pr = self.progress.setdefault(t["course"], {})
                    pr["section"] = f"{t['title']}  {int(cur)}/{int(dur)}s"
                    pr["minutes"] = round(state.course_minutes(t["course"]) + elapsed, 1)
                if st.get("ended") or (dur and cur >= dur - 1.5) or elapsed >= 120:
                    finish(tab)
            live_now = state.total_minutes() + sum(
                (time.time() - t["start"]) / 60.0 for t in tabs if t.get("task")
            )
            self.live_total = live_now
            rounds += 1
            if rounds % 20 == 0:
                detail = "  ".join(
                    f"T{t['k']}={t.get('last', '空闲')}" for t in tabs
                )
                self.log(f"[i] 心跳：已完成 {state.total_minutes():.0f} + "
                         f"正在播 {live_now - state.total_minutes():.0f} = "
                         f"{live_now:.0f}/{total_target:.0f} 分钟 | "
                         f"活动 {active}/{len(tabs)} | 队列 {q.qsize()} | {detail}")
            if active == 0 and q.empty():
                break
            try:
                s.page.wait_for_timeout(3000)
            except Exception:
                break

        for tab in tabs:
            finish(tab)
            try:
                tab["page"].close()
            except Exception:
                pass

        if state.total_minutes() + 0.5 >= total_target:
            self.log(f"[✓] 已达标：{state.total_minutes():.0f}/{total_target:.0f} 分钟")
        else:
            left = total_target - state.total_minutes()
            self.log(f"[!] 所有小节都挂完了，还差 {left:.0f} 分钟没达标")
            self.log("[!] 说明这批课程的视频总时长不够。可以：① 加课程；② 降低合计目标；"
                     "③ 去看看平台的学习时长是不是按真实时间累计")

    def _open_course(self, page, course: dict) -> bool:
        url = (course.get("term_url") or "").strip()
        if not url:
            return False
        try:
            page.goto(url, wait_until="domcontentloaded")
            page.wait_for_timeout(3000)
        except Exception:
            return False
        return True

    def _sync(self, payload: dict[str, Any]) -> None:
        """把平台上的「学习时长」读回来，存到本地并更新界面。"""
        cfg = build_config(payload)
        courses = [c for c in cfg.courses if c.get("term_url")]
        if not courses:
            raise ValueError("还没有定位到课程，先点「② 按名字自动找课」")

        state = State(cfg.state_dir / "progress.json")
        self.message = "正在读取平台学习时长…"
        with Session(cfg, self.log) as s:
            self._require_user(s)
            for c in courses:
                name = c["name"]
                try:
                    s.page.goto(c["term_url"], wait_until="domcontentloaded")
                    s.page.wait_for_timeout(4000)
                    # 「学习时长」在播放页右上角，先点「继续学习」进播放器
                    for label in ("继续学习", "开始学习", "继续播放"):
                        try:
                            btn = s.page.get_by_text(label, exact=False).first
                            if btn.count() and btn.is_visible():
                                btn.click(timeout=5000)
                                s.page.wait_for_timeout(5000)
                                self.log(f"[i] {name} 已进入播放页")
                                break
                        except Exception:
                            continue
                    got = read_study(s.page, self.log)
                except Exception as e:  # noqa: BLE001
                    self.log(f"[!] {name} 读取失败：{e}")
                    continue
                if not got:
                    self.log(f"[!] {name} 没读到学习时长（页面可能又改版了）")
                    continue
                mins = int(got.get("video_minutes") or 0)
                state.set_server_minutes(name, mins, got)
                with self.lock:
                    pr = self.progress.setdefault(name, {})
                    pr["server"] = mins
                    pr["progress"] = got.get("progress", "")
                self.log(f"[✓] {name}：平台 {mins} 分钟"
                         f"（课时进度 {got.get('progress', '?')}，"
                         f"已看 {got.get('video_count', '?')} 个视频）")

        total = state.server_total()
        self.live_total = float(total)  # 让总进度框直接显示平台读数
        self.goal_minutes = float(cfg.targets["total_hours"]) * 60
        self.result = {"server_total": total,
                       "per_course": {c["name"]: state.server_minutes(c["name"])
                                      for c in courses}}
        self.message = f"平台合计 {total} 分钟"
        self.log(f"[✓] 平台读数合计 {total} 分钟（目标 "
                 f"{float(cfg.targets['total_hours']) * 60:.0f} 分钟）")

    def _report(self, payload: dict[str, Any]) -> None:
        cfg = build_config(payload)
        if not cfg.courses:
            raise ValueError("还没有添加课程")
        self.message = "正在抓取学习时长并截图…"
        with Session(cfg, self.log) as s:
            data = Reporter(cfg, s, self.log).run()
        self.result = data
        self.message = f"报告已生成，服务端合计 {data.get('sum_minutes', 0)} 分钟"
