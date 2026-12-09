#!/usr/bin/env python
"""挂课宝 · 本地 Web 界面

    py -3 app.py            # 启动后自动打开浏览器
    py -3 app.py --port 8766 --no-browser
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from mooc.job import Job
from mooc.paths import app_dir, res_dir

ROOT = app_dir()          # 可写：state/、ui_config.json
WEB = res_dir() / "web"   # 只读资源
CFG = ROOT / "ui_config.json"
JOB = Job()

DEFAULT_CFG = {
    "settings": {
        "headless": True,
        "speed": 1.0,
        "mute": True,
        "total_hours": 11.5,
        "per_course_minutes": 0,
        "parallel": 1,
        "keep_alive_seconds": 45,
        "skip_finished": True,
    },
    "courses": [
        {"name": "理解马克思", "term_url": "", "target_minutes": 0},
        {"name": "马克思主义经典著作领读", "term_url": "", "target_minutes": 0},
        {"name": "马克思主义哲学史", "term_url": "", "target_minutes": 0},
        {"name": "马克思主义中国化原著导读", "term_url": "", "target_minutes": 0},
        {"name": "21世纪国外马克思主义哲学若干重大问题研究", "term_url": "", "target_minutes": 0},
    ],
}


def load_cfg() -> dict:
    if CFG.exists():
        try:
            return json.loads(CFG.read_text(encoding="utf-8"))
        except Exception:
            pass
    return json.loads(json.dumps(DEFAULT_CFG))


def save_cfg(data: dict) -> None:
    CFG.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


class Handler(BaseHTTPRequestHandler):
    server_version = "GuakeBao/1.0"

    def log_message(self, fmt, *args):  # 静音访问日志
        pass

    # ---------- 工具 ----------
    def _json(self, obj, code: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return {}

    def _file(self, rel: str) -> None:
        p = (WEB / rel).resolve()
        if not str(p).startswith(str(WEB.resolve())) or not p.exists() or p.is_dir():
            self.send_error(404)
            return
        ctype = mimetypes.guess_type(str(p))[0] or "application/octet-stream"
        data = p.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if "text" in ctype or "javascript" in ctype or "json" in ctype else ""))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    # ---------- 路由 ----------
    def do_GET(self):  # noqa: N802
        path = urlparse(self.path).path
        if path == "/api/state":
            return self._json(JOB.snapshot())
        if path == "/api/config":
            return self._json(load_cfg())
        if path == "/api/version":
            try:
                v = int((WEB / "index.html").stat().st_mtime)
            except Exception:
                v = 0
            return self._json({"v": v})
        if path.startswith("/shots/"):
            return self._shot(path[len("/shots/"):])
        if path.startswith("/assets/"):
            return self._asset(path[len("/assets/"):])
        if path in ("", "/"):
            return self._file("index.html")
        return self._file(path.lstrip("/"))

    def _asset(self, name: str) -> None:
        """图标等静态资源。"""
        from urllib.parse import unquote

        base = (res_dir() / "assets").resolve()
        p = (base / unquote(name)).resolve()
        if base not in p.parents or not p.exists() or p.is_dir():
            self.send_error(404)
            return
        data = p.read_bytes()
        ctype = "image/png" if p.suffix.lower() == ".png" else "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "max-age=3600")
        self.end_headers()
        self.wfile.write(data)

    def _shot(self, name: str) -> None:
        """把 state/shots 里的截图直接发给页面。"""
        from urllib.parse import unquote

        base = (ROOT / "state" / "shots").resolve()
        p = (base / unquote(name)).resolve()
        if base not in p.parents or not p.exists() or p.is_dir():
            self.send_error(404)
            return
        data = p.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):  # noqa: N802
        path = urlparse(self.path).path
        body = self._read_json()

        if path == "/api/config":
            save_cfg(body)
            return self._json({"ok": True})

        if path == "/api/stop":
            JOB.stop()
            return self._json({"ok": True})

        task_map = {
            "/api/login": "login",
            "/api/discover": "discover",
            "/api/run": "run",
            "/api/report": "report",
            "/api/sync": "sync",
        }
        if path in task_map:
            if body.get("save"):
                save_cfg(body)
            ok, err = JOB.launch(task_map[path], body)
            return self._json({"ok": ok, "error": err}, 200 if ok else 409)

        return self._json({"ok": False, "error": "unknown endpoint"}, 404)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()

    srv = None
    port = a.port
    for cand in range(a.port, a.port + 8):
        try:
            srv = ThreadingHTTPServer((a.host, cand), Handler)
            port = cand
            break
        except OSError:
            print(f"[i] 端口 {cand} 被占用，换下一个", flush=True)

    if srv is None:
        print("[x] 8765-8772 全部被占用，请关掉占用程序后重试", flush=True)
        return 2
    if port != a.port:
        print(f"[i] 实际使用端口 {port}", flush=True)

    url = f"http://{a.host}:{port}/"
    print("=" * 46, flush=True)
    print(f"  挂课宝已启动：{url}", flush=True)
    print("  没自动打开浏览器就手动复制上面这行地址", flush=True)
    print("  关闭本窗口即停止服务", flush=True)
    print("=" * 46, flush=True)

    if not a.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
