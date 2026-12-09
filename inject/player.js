/* ============================================================
 * player.js —— 注入到播放器所在 frame 的自动播放脚本
 *
 * 设计原则：不伪造接口，让真实播放器自己往服务端上报。
 * 我们只做四件事：
 *   1) 找到 <video> 并设成指定倍速、静音、自动 playback
 *   2) 对抗「暂停/未聚焦/后台标签」导致计时中断
 *   3) 定时派发鼠标动作，配合父页面的 keep-alive
 *   4) 把 currentTime / duration / paused 暴露成 window.__moocStatus
 * 传入配置：window.__MOOC_CFG__ = {speed, mute, keepAliveMs}
 * ============================================================ */
(function () {
  if (window.__MOOC_INJECTED__) return;
  window.__MOOC_INJECTED__ = true;

  const CFG = Object.assign(
    { speed: 2.0, mute: true, keepAliveMs: 45000, watchdogMs: 3000 },
    window.__MOOC_CFG__ || {}
  );

  const STATUS = {
    found: false,
    current: 0,
    duration: 0,
    paused: true,
    ended: false,
    rate: CFG.speed,
    plays: 0,
    updated: Date.now(),
    error: null,
  };
  window.__moocStatus = STATUS;

  let video = null;

  /* ---------- 1. 找 video ---------- */
  function pickVideo() {
    const cands = Array.from(document.querySelectorAll("video"));
    if (!cands.length) return null;
    // 优先时长最长的那个（广告/预览片很短）
    cands.sort((a, b) => (b.duration || 0) - (a.duration || 0));
    return cands[0];
  }

  /* ---------- 2. 强制播放 ---------- */
  function forcePlay() {
    if (!video) return;
    try {
      if (CFG.mute) {
        video.muted = true;
        video.volume = 0;
      }
      if (Math.abs((video.playbackRate || 1) - CFG.speed) > 1e-3) {
        video.playbackRate = CFG.speed;
      }
      if (video.paused || video.ended === false && video.readyState < 2) {
        const p = video.play();
        if (p && typeof p.catch === "function") p.catch(() => {});
      }
    } catch (e) {
      STATUS.error = String(e);
    }
  }

  /* ---------- 3. 拦截各种"暂停" ---------- */
  function hookEvents() {
    if (!video) return;
    // 页面隐藏触发的暂停 → 立刻续播
    document.addEventListener("visibilitychange", () => setTimeout(forcePlay, 300), true);
    window.addEventListener("blur", () => setTimeout(forcePlay, 300), true);
    video.addEventListener("pause", () => {
      // 用户/系统都续播；真正的播完交给 watchdog 判 ended
      if (!video.ended) setTimeout(forcePlay, 200);
    });
    video.addEventListener("ratechange", () => {
      if (Math.abs(video.playbackRate - CFG.speed) > 1e-3) {
        setTimeout(() => { try { video.playbackRate = CFG.speed; } catch (e) {} }, 50);
      }
    });
    video.addEventListener("play", () => { STATUS.plays += 1; });
    video.addEventListener("ended", () => { STATUS.ended = true; });
  }

  /* ---------- 4. 弹窗自动关闭 ---------- */
  const POPUP_TEXTS = ["继续学习", "继续播放", "我知道了", "知道了", "确定", "确认", "稍后再说"];
  function dismissPopups() {
    try {
      const clickable = document.querySelectorAll(
        "button, a, div[role='button'], span, .ux-btn, .u-btn"
      );
      for (const el of clickable) {
        const t = (el.innerText || "").trim();
        if (t && t.length <= 8 && POPUP_TEXTS.includes(t)) {
          const r = el.getBoundingClientRect();
          if (r.width > 0 && r.height > 0) el.click();
        }
      }
    } catch (e) {}
  }

  /* ---------- 5. 假装有人操作 ---------- */
  function humanNoise() {
    try {
      const opts = { bubbles: true, cancelable: true, view: window };
      document.dispatchEvent(new MouseEvent("mousemove", Object.assign({
        clientX: 60 + Math.random() * 800,
        clientY: 60 + Math.random() * 500,
      }, opts)));
      document.dispatchEvent(new MouseEvent("mousedown", Object.assign({ button: 0 }, opts)));
      document.dispatchEvent(new MouseEvent("mouseup", Object.assign({ button: 0 }, opts)));
      window.dispatchEvent(new Event("focus"));
    } catch (e) {}
  }

  /* ---------- 6. 主循环 ---------- */
  let ticks = 0;
  function tick() {
    if (!video || !video.isConnected) {
      video = pickVideo();
      if (video) {
        STATUS.found = true;
        hookEvents();
        forcePlay();
      }
    } else {
      forcePlay();
    }

    if (video) {
      STATUS.current = video.currentTime || 0;
      STATUS.duration = isFinite(video.duration) ? video.duration : 0;
      STATUS.paused = !!video.paused;
      STATUS.ended = !!video.ended;
      STATUS.rate = video.playbackRate;
      STATUS.updated = Date.now();
    }

    ticks += 1;
    if (ticks % 5 === 0) dismissPopups();
    if (Date.now() % 2 === 0) humanNoise();
  }

  setInterval(tick, 1000);
  setInterval(dismissPopups, 2500);
  setInterval(humanNoise, Math.max(5000, CFG.keepAliveMs));
  window.addEventListener("load", tick);
  tick();

  /* ---------- 7. 供 Python 侧调用 ---------- */
  window.__moocSetSpeed = (s) => { CFG.speed = s; forcePlay(); };
  window.__moocPlay = forcePlay;
  window.__moocStatusFn = () => ({
    found: STATUS.found,
    current: STATUS.current,
    duration: STATUS.duration,
    paused: STATUS.paused,
    ended: STATUS.ended,
    rate: STATUS.rate,
    error: STATUS.error,
  });
})();
