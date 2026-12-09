# 给 Codex 的任务书 · mooc-auto v2

> 把这份文件整份贴给 Codex，它会知道现在有什么、要做什么、怎么验收。

## 0. 项目背景

学校课程《辨与思》要求在中国大学MOOC（https://www.icourse163.org）完成 5 门慕课，
每门 **视频学习时长 ≥ 2 小时 15 分**，5 门合计 **≥ 11.5 小时**，全平台数据由老师后台核对，
未完成直接判 F。需要一个「挂课宝」式工具自动跑满并自动出对账截图。

## 1. 现状（已经写好了，别推倒重来）

仓库 `mooc-auto/` 已实现 v1，可运行：

| 文件 | 作用 |
|---|---|
| `run.py` | CLI：`login` / `discover` / `run` / `report` / `all` |
| `mooc/config.py` | YAML 配置合并，`mode: safe/fast/turbo → 1/2/8 倍速` |
| `mooc/selectors.py` | 所有 DOM 选择器集中在这一处（含候选列表） |
| `mooc/browser.py` | Playwright 启动、stealth init script、`storage_state` 持久化 |
| `mooc/driver.py` | 找章节 → 逐节点击 → 找 video frame → 注入 → 轮询进度 → 卡死重载 → 断点记录 |
| `mooc/state.py` | `progress.json`：已完成小节、每门课累计分钟 |
| `mooc/report.py` | 打开「学习时长」弹窗抓数、截图、生成对账 md/csv |
| `inject/player.js` | 注入播放器：倍速保活、pause 续播、弹窗自动关、状态回报 |

技术路线已定：**不逆向接口，Playwright 驱动真实播放器**（心跳由播放器自己上报，最不易失效）。

## 2. 你需要完成的 6 件事（按优先级）

### P0 — 让它在真实页面上跑通
1. 用 `py -3 run.py login` 登录后，打开学习页，**用 Playwright 打印真实 DOM**，把
   `mooc/selectors.py` 里 `section_item` / `study_time_entry` / `popup_buttons`
   改成当前线上版本真正命中的选择器（每项保留 2~3 个候选）。
2. 跑 `py -3 run.py run --course 0 --limit 2`，确认：能点击小节、能找到 `<video>`、
   进度百分比会涨、结束后 `state/progress.json` 有记录。截日志给我看。

### P1 — 时长目标闭环
3. `driver.py` 增加「按目标时长」而不是「按章节」的执行模式：
   - 读取 `targets.per_course_min_hours`，某门课本地累计分钟达标后**不再往下播**，直接切下一门。
   - 章节播完但目标没到 → 从头重播一遍（重播通常仍计入时长，需实测确认）。
   - 每门课结束时打印 `已挂 X 分钟 / 需 135 分钟`。
4. `state.py` 增加「按服务端数字对账」：`report` 抓到的 `视频学习时长` 写回 `state`，
   与本地累计分钟做偏差报表（本地多算/少算都能看出来）。

### P2 — 稳定性
5. 加了三条自愈：
   - 点击小节后 45s 内没出现 `<video>` → 换下一个 `section_item` 候选重试。
   - 播放中 `frame` 连续 3 次取不到状态 → 重新 `_video_frame()` 并重注入。
   - 整门课连续 5 节失败 → 保存截图 + 跳过该课，继续下一门（不要整程序退出）。
6. 日志落盘 `state/logs/run-YYYYMMDD-HHMM.log`（同时输出到控制台）。

### P3 — 可用性
7. `config.yaml` 支持多账号：

```yaml
accounts:
  - name: 张三
    storage_state: state/zhangsan.json
  - name: 李四
    storage_state: state/lisi.json
```

每个账号独立 `state/<name>/` 目录、独立浏览器上下文，**串行**跑（并发会互踢）。
8. 结束时可选推送：Server酱 / 企业微信机器人 / Bark，把对账表推手机。webhook 从配置读，代码里不写死。

## 3. 硬约束（违反就白做）

- **禁止**修改 `currentTime`、禁止伪造 `addVideoPlayRecord` 之类的接口调用作为主路径。
  主路径必须是真实播放。协议层只能作为注释里的备选说明。
- **禁止**并发跑同一账号。
- 默认 `speed` 不得高于 **2.0**；`turbo(8x)` 只能手动开，用于短片段自测。
- 单节最长挂 60 分钟（`max_seconds_per_section`），必须保留，防止死循环。
- 所有输出文件写到 `state/` 下；不要往项目根目录扔临时文件。
- 代码风格沿用现有的：类型注解 + 中文日志 + `log=print` 可注入。

## 4. 验收标准

| # | 验收项 | 判定 |
|---|---|---|
| 1 | `py -3 run.py run --course 0 --limit 2` 退出码 0，日志里有 `✔ 完成` | 必过 |
| 2 | `progress.json` 里出现该课程该小节的完成时间戳 | 必过 |
| 3 | `py -3 run.py report` 产出 6 张 png + `学习时长对账.md`，表格有数字不是 `?` | 必过 |
| 4 | 5 门课分项分钟数之和 ≥ 690，且 `report` 打印全 ✅ | 目标 |
| 5 | 断网/关页面/会话过期三种异常各注入一次，程序不崩溃且给出可读日志 | 必过 |
| 6 | `ruff check .` 无 error，`python -m compileall .` 通过 | 必过 |

## 5. 快速上下文（省得你重读 PPT）

- 平台：中国大学MOOC，学习页 `https://www.icourse163.org/learn/<school>-<cid>?tid=<term>#/learn/content`
- 五门课：理解马克思 / 马克思主义经典著作领读 / 马克思主义哲学史 / 马克思主义中国化原著导读 / 21世纪国外马克思主义哲学若干重大问题研究
- 「学习时长」弹窗三项：`课时学习进度 x/y`、`视频学习时长 x分钟`、`视频观看个数 x个`
- 个人中心：`https://www.icourse163.org/mycourse/learning.htm`
- 数据**隔天更新**，当天刷完当天看不到数字

## 6. 交付物

1. 改完的代码（保持现有目录结构）
2. `CHANGELOG.md` 记录 P0~P3 各自改了什么
3. 一段 20 行以内的 `QUICKSTART.md`：从零到跑满的最短命令序列
4. 上面「验收标准」6 项的实测输出（日志片段 + 报告截图）
