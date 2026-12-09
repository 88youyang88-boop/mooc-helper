#!/usr/bin/env python
"""挂课宝 · 桌面版

在自己的窗口里跑界面，不依赖系统浏览器（用 Windows 自带的 WebView2）。

    py -3 desktop.py
"""

from __future__ import annotations

import socket
import sys
import threading
import traceback
import webbrowser
from http.server import ThreadingHTTPServer

# 复用 app.py 里的请求处理与任务管理
from app import Handler  # noqa: E402

TITLE = "挂课宝 · 慕课时长助手"


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_server() -> tuple[ThreadingHTTPServer, str]:
    port = free_port()
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True, name="http")
    t.start()
    return srv, f"http://127.0.0.1:{port}/"


def main() -> int:
    srv, url = start_server()
    print(f"[i] 本地服务 {url}", flush=True)

    try:
        import webview
    except ImportError:
        print("[X] 缺少 pywebview，先跑：py -3 -m pip install pywebview", flush=True)
        webview = None

    if webview is not None:
        try:
            window = webview.create_window(
                TITLE, url,
                width=1320, height=900,
                min_size=(980, 680),
                background_color="#f4f6fa",
                text_select=True,
                easy_drag=False,
            )
            print("[i] 正在打开窗口…（关闭窗口即退出）", flush=True)
            webview.start()
            srv.shutdown()
            return 0
        except Exception:
            print("[!] WebView2 窗口启动失败，退回浏览器方式：", flush=True)
            traceback.print_exc()

    # 兜底：没有 WebView2 就用默认浏览器
    webbrowser.open(url)
    print(f"[i] 已用浏览器打开：{url}\n    按 Ctrl+C 退出", flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        srv.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
