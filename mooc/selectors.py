"""页面选择器集中管理：一个语义可以给多个候选，按顺序试。

icourse163 的 DOM 会随版本变，改版时只需要改这一个文件。
每个 key 都是 candidates 列表；driver 用 first_present() 找第一个能命中的。
"""

SEL: dict[str, list[str]] = {
    # ---------- 登录 ----------
    "login_link": [
        "text=登录",
        "a[href*='login']",
        "#j-loginBtn",
    ],
    "logged_in_marker": [
        ".ux-login-user",
        ".j-userInfo",
        "a[href*='/mycourse/']",
        "text=个人中心",
    ],
    # ---------- 学习页左侧章节树 ----------
    # 正则/属性双保险；改版时优先调这里
    "section_item": [
        ".j-chapter-item",
        ".u-coursetree li a",
        "#j-coursewareList li a",
        ".courseTree a",
        "a[href*='#/learn/content']",
    ],
    "section_item_alt": [
        "li[data-type='detail'] a",
        "div.catalog a",
    ],
    # ---------- 播放器 ----------
    "video": ["video", "video.vjs-tech", "#video", ".prism-player video"],
    # 各种弹窗的关闭按钮/确认文案
    "popup_buttons": [
        "text=继续学习",
        "text=继续播放",
        "text=我知道了",
        "text=知道了",
        "text=确定",
        "text=确认",
        "text=稍后再说",
    ],
    # ---------- 学习时长弹窗（截图 2~6 要用） ----------
    "study_time_entry": [
        "text=学习时长",
        "[title='学习时长']",
        ".j-learnTime",
    ],
    "study_time_modal": [
        ".ux-modal",
        ".u-modal",
        "[class*='modal']",
    ],
}

# 学习时长弹窗里的三项指标（用于 report 抓数）
STUDY_STAT_LABELS = {
    "lesson_progress": "课时学习进度",
    "video_minutes": "视频学习时长",
    "video_count": "视频观看个数",
}


def first_present(page, keys: list[str], timeout_each: int = 1500):
    """返回第一个能定位到的 locator；全都不中返回 None。"""
    for k in keys:
        try:
            loc = page.locator(k).first
            loc.wait_for(state="attached", timeout=timeout_each)
            return loc
        except Exception:
            continue
    return None


def query_any(page, keys: list[str]):
    """不等待，直接问 DOM 里有没有。"""
    for k in keys:
        try:
            loc = page.locator(k)
            if loc.count() > 0:
                return loc
        except Exception:
            continue
    return None
