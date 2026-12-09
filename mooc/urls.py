"""把各种形态的学习页地址统一成新界面 /mooc/learn/ 形式。"""

from __future__ import annotations

import re

BASE = "https://www.icourse163.org"


def normalize_term_url(url: str) -> str:
    """把老地址 /learn/X?tid=Y 换新地址 /mooc/learn/X/content?tid=Y。

    新课全靠新界面（data-testid），老界面结构完全不同，枚举会 0 节。
    """
    if not url:
        return url
    u = url.strip()
    if "/mooc/learn/" in u:
        return u

    m = re.search(r"/learn/([\w\-]+)(?:\?([^#]*))?", u)
    if not m:
        return u
    cid, query = m.group(1), (m.group(2) or "")
    tid = ""
    mt = re.search(r"tid=(\d+)", query)
    if mt:
        tid = mt.group(1)
    if not tid:
        mt = re.search(r"tid=(\d+)", u)
        if mt:
            tid = mt.group(1)
    if not tid:
        return u
    return f"{BASE}/mooc/learn/{cid}/content?tid={tid}"
