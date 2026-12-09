"""中国大学MOOC rpc 客户端：一句话封装 addVideoPlayRecord / getVideoToken 这类接口。

不写死接口名和字段名——全部从抓包模板里来（见 capture.py / analyze.py）。
"""

from __future__ import annotations

import json
import random
import time
from typing import Any

import requests


class RpcError(RuntimeError):
    pass


class RpcClient:
    def __init__(self, template: dict[str, Any], log=print):
        self.tpl = template
        self.log = log
        self.base = template.get("base_url", "https://www.icourse163.org").rstrip("/")
        self.csrf = template.get("csrf_key") or ""

        self.s = requests.Session()
        self.s.headers.update(template.get("headers") or {})
        for c in template.get("cookies") or []:
            try:
                self.s.cookies.set(c["name"], c["value"], domain=c.get("domain"),
                                   path=c.get("path", "/"))
            except Exception:
                pass
        self.s.headers.setdefault("Content-Type",
                                  "application/x-www-form-urlencoded; charset=UTF-8")
        self.s.headers.setdefault("X-Requested-With", "XMLHttpRequest")
        self.s.headers.setdefault("Origin", self.base)

    # ---------- 底层 ----------

    def _url(self, path: str) -> str:
        if path.startswith("http"):
            return path.replace("{csrf}", self.csrf)
        p = path if path.startswith("/") else "/" + path
        return f"{self.base}{p}".replace("{csrf}", self.csrf)

    def post(self, path: str, data: dict[str, Any] | None = None,
             retries: int = 2) -> dict[str, Any]:
        url = self._url(path)
        last: Exception | None = None
        for attempt in range(retries + 1):
            try:
                r = self.s.post(url, data=data or {}, timeout=20)
                if r.status_code != 200:
                    raise RpcError(f"HTTP {r.status_code} {url}")
                try:
                    j = r.json()
                except ValueError:
                    raise RpcError(f"非 JSON 响应（可能掉登录）：{r.text[:200]}")
                code = j.get("code") if isinstance(j, dict) else None
                if code not in (None, 0, "0", 200):
                    raise RpcError(f"业务码 {code}: {str(j)[:200]}")
                return j
            except Exception as e:  # noqa: BLE001
                last = e
                time.sleep(1.2 * (attempt + 1) + random.uniform(0, 0.6))
        raise RpcError(str(last))

    def get(self, path: str, params: dict | None = None) -> dict:
        url = self._url(path)
        r = self.s.get(url, params=params, timeout=20)
        r.raise_for_status()
        return r.json()


def fill(template: dict[str, Any], mapping: dict[str, Any]) -> dict[str, Any]:
    """把捕获到的请求字段模板里的指定字段替换成目标值，其余原样保留。"""
    out = dict(template)
    for k, v in mapping.items():
        if k in out:
            out[k] = v
    return out


def refresh_time_fields(template: dict[str, Any], now_ms: int | None = None) -> dict[str, Any]:
    """时间戳类字段每轮刷新，否则服务端会觉得是一个请求重放。"""
    now_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    now_s = now_ms // 1000
    out = dict(template)
    for k in list(out):
        lk = k.lower()
        if lk in ("t", "ts", "timestamp", "time", "_t", "rtime"):
            out[k] = now_ms if len(str(out[k])) >= 13 else now_s
        elif lk in ("nonce", "rand", "random"):
            out[k] = str(random.randint(10**7, 10**8 - 1))
    return out
