from __future__ import annotations

from pathlib import Path

from playwright.sync_api import Browser, BrowserContext, Page, sync_playwright

from .config import Config

# 去自动化指纹 + 屏蔽后台标签页降速（播放器会因此暂停计时）
STEALTH_JS = r"""
Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
Object.defineProperty(navigator, 'languages', {get: () => ['zh-CN', 'zh']});
Object.defineProperty(navigator, 'plugins', {get: () => [1, 2, 3, 4, 5]});
try { window.chrome = window.chrome || {runtime: {}}; } catch (e) {}

// 关键：让页面以为一直处于可见/聚焦状态，否则播放器暂停、不计时长
try {
  Object.defineProperty(document, 'hidden', {get: () => false, configurable: true});
  Object.defineProperty(document, 'visibilityState', {get: () => 'visible', configurable: true});
  Object.defineProperty(document, 'webkitHidden', {get: () => false, configurable: true});
  document.hasFocus = () => true;
} catch (e) {}
"""


class Session:
    """一个浏览器上下文的生命周期封装。"""

    def __init__(self, cfg: Config, log=print, use_state: bool = True):
        self.cfg = cfg
        self.log = log
        self.use_state = use_state
        self._pw = None
        self.browser: Browser | None = None
        self.ctx: BrowserContext | None = None
        self.page: Page | None = None

    # ---- with Session(cfg) as s: ----
    def __enter__(self) -> "Session":
        self.start()
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def start(self) -> None:
        b = self.cfg.browser
        self._pw = sync_playwright().start()
        launch_kwargs = {"headless": bool(self.cfg.account.get("headless")),
                         "slow_mo": int(b.get("slow_mo") or 0)}
        want = (b.get("channel") or "").strip()
        # 依次尝试：配置指定 → Edge（Windows 自带，不占体积）→ Chrome → 自带 chromium
        chain = [x for x in (want, "msedge", "chrome") if x]
        self.browser = None
        for ch in chain:
            try:
                self.browser = self._pw.chromium.launch(channel=ch, **launch_kwargs)
                self.log(f"[i] 使用浏览器：{ch}")
                break
            except Exception:
                continue
        if self.browser is None:
            try:
                self.browser = self._pw.chromium.launch(**launch_kwargs)
                self.log("[i] 使用浏览器：内置 chromium")
            except Exception as e:
                raise RuntimeError(
                    f"没有可用的浏览器：{e}\n"
                    "本机需要安装 Edge 或 Chrome，或执行 playwright install chromium"
                ) from None

        vp = b.get("viewport") or {}
        ctx_kwargs = {
            "locale": b.get("locale") or "zh-CN",
            "viewport": {"width": int(vp.get("width", 1600)),
                         "height": int(vp.get("height", 900))},
            "device_scale_factor": 1,
        }
        if b.get("user_agent"):
            ctx_kwargs["user_agent"] = b["user_agent"]
        if self.use_state and self.cfg.state_path.exists():
            ctx_kwargs["storage_state"] = str(self.cfg.state_path)
            self.log(f"[i] 复用会话 {self.cfg.state_path}")
        elif self.use_state:
            self.log("[i] 无已保存会话，将走首次登录")
        else:
            self.log("[i] 登录模式：使用干净浏览器，不带旧 cookie")

        self.ctx = self.browser.new_context(**ctx_kwargs)
        self.ctx.add_init_script(STEALTH_JS)
        self.ctx.set_default_timeout(30_000)
        self.page = self.ctx.new_page()
        # 视频不需要真解码，省 CPU
        self.page.add_init_script(
            "Object.defineProperty(HTMLMediaElement.prototype,'muted',"
            "{get(){return this.__mute!==false},set(v){this.__mute=v;},configurable:true});"
            "window.__moocMute=true;"
        )

    def save_state(self) -> None:
        if not self.ctx:
            return
        self.cfg.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.ctx.storage_state(path=str(self.cfg.state_path))
        self.log(f"[i] 会话已保存 {self.cfg.state_path}")

    def close(self) -> None:
        try:
            if self.ctx:
                self.ctx.close()
        except Exception:
            pass
        try:
            if self.browser:
                self.browser.close()
        except Exception:
            pass
        try:
            if self._pw:
                self._pw.stop()
        except Exception:
            pass

    # ---- 常用动作 ----
    def goto(self, url: str, wait: str = "domcontentloaded") -> None:
        assert self.page
        self.page.goto(url, wait_until=wait)

    @staticmethod
    def player_js() -> str:
        from .paths import res_dir

        p = res_dir() / "inject" / "player.js"
        return p.read_text(encoding="utf-8")
