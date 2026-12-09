# 挂课宝 · 慕课时长助手

中国大学MOOC（icourse163）的学习时长自动化工具。带独立桌面窗口，课程、目标时长、并行数都在界面上配，跑完自动出对账截图。

## 直接下载（Windows，免安装）

**[⬇ 点这里下载 mooc-helper-v1.0.0-win64.zip（58.8 MB）](https://github.com/88youyang88-boop/mooc-helper/releases/latest/download/mooc-helper-v1.0.0-win64.zip)**

下载后 → 解压 → 双击 `挂课宝.exe` → ①登录 → ②找课 → ③开始挂课。

不需要装 Python，不需要装浏览器（走系统自带的 Edge，Win10/11 都有）。

![界面](docs/ui.png)

## 特点

- **独立窗口**：pywebview + 系统 WebView2，不是浏览器标签页
- **按名字找课**：只填课程名，自动在「我的课程」里定位；没加入的会自动搜索并加入（点「免费学习」+ 同意诚信协议）
- **多标签页并行**：一个浏览器里开 N 个标签页，同时挂不同小节 / 不同课程，时间可叠加
- **自动阻止睡眠**：开始挂课时自动让系统不睡，停止后恢复，电脑设置一律不用动
- **断点续挂**：每节完成记到 `state/lessons`，中断重跑接着来，不重复挂
- **实时进度**：总进度条 + 已完成/还差/完成度/预计还需 四联数据，每秒刷新
- **对账**：读平台的「视频学习时长」，出 6 张截图 + 差额表

## 快速开始（源码运行）

```bash
pip install -r requirements.txt
python -m playwright install chromium   # 或者直接用系统 Edge，可跳过
python desktop.py
```

需要 Python 3.10+。Windows 10/11 自带 Edge，浏览器会自动走 `msedge` 通道，不需要额外下载 Chromium。

## 打包成 exe

```bash
pip install pyinstaller
pyinstaller --noconfirm --windowed --name "挂课宝" --icon assets/icon.ico ^
  --add-data "web;web" --add-data "inject;inject" --add-data "assets;assets" ^
  --collect-all playwright --collect-all webview desktop.py
```

产物在 `dist/挂课宝/`，整个文件夹拷走即可用，目标机器不用装 Python。

## 工作方式

**不伪造接口，驱动真实播放器。** 用 Playwright 打开真实页面，往播放器里注入脚本让 `<video>` 正常播放，让平台自己上报学习时长。

```
拦截/注入的四件事：
1. 找到 <video>，静音播放
2. 覆写 document.hidden / hasFocus，防止切后台被暂停计时
3. 每 45 秒派发鼠标动作，配合「继续学习」弹窗自动关闭
4. 把 currentTime/duration 暴露给 Python 侧轮询
```

枚举小节时先展开所有折叠章节，再读 `data-testid="course-outline-unit-link"`，老式 `/learn/X?tid=Y` 地址会自动改写成 `/mooc/learn/X/content?tid=Y`。

## 目录

```
mooc-auto/
├─ desktop.py          桌面窗口入口（pywebview）
├─ app.py              本地 HTTP 服务 + API
├─ web/index.html      界面（单文件）
├─ inject/player.js    注入播放器的脚本
├─ assets/icon.ico     图标
└─ mooc/
   ├─ job.py           任务队列、登录、找课、挂课调度
   ├─ driver.py        页面操作：枚举小节、播放、抓状态
   ├─ finder.py        按名字找课 / 搜索 / 自动加入
   ├─ stat.py          读平台「学习时长」弹窗
   ├─ report.py        截图与对账
   ├─ browser.py       浏览器启动与会话
   ├─ state.py         断点与时长记录
   └─ urls.py          学习页地址归一化
```

## 注意事项

- **`state/` 目录含登录态，已被 .gitignore 排除，不要提交**
- 平台按真实播放时间计时，倍速不会加速计时，建议保持 1.0x
- 同一账号并发太多容易被风控，建议 4–8 个标签页
- 平台改版会导致选择器失效，选择器集中在 `mooc/driver.py`、`mooc/stat.py`、`mooc/selectors.py`

## License

仅供学习交流使用，请遵守所在平台的服务条款。
