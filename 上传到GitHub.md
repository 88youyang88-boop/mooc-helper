# 手把手教你传到 GitHub（从零开始）

你已经有的东西：本地仓库，2 次提交，分支叫 `main`，36 个文件。
你现在没有的东西：GitHub 账号、远程仓库、推送凭据。

下面两条路，**选一条走完就行**。新手强烈建议走【路线 A】。

---

# 路线 A：用 GitHub Desktop（图形界面，不用敲命令，推荐）

## A1. 注册 GitHub 账号（已有账号跳到 A2）

1. 浏览器打开 <https://github.com/signup>
2. 填邮箱 → 设密码 → 起用户名（英文/数字，这个会出现在你的仓库地址里）
3. 收邮件，填验证码
4. 完事

> 国内访问 github.com 有时很慢或打不开。如果打不开，先解决网络问题再继续，后面每一步都依赖它。

## A2. 装 GitHub Desktop

1. 打开 <https://desktop.github.com/>
2. 点 **Download for Windows**
3. 双击下载的 `GitHubDesktopSetup.exe`，一路下一步
4. 装完打开，点 **Sign in to GitHub.com**
5. 浏览器会弹出授权页，点 **Authorize desktop**，回到软件就登上了

## A3. 把本地仓库加进去

1. 软件左上角菜单 **File → Add local repository...**
2. 弹窗里点 **Choose...**，选中这个文件夹：

```
C:\Users\Administrator\Documents\deepseek-harness\default-workspace\mooc-auto
```

3. 点 **Add repository**
4. 左边栏出现仓库名，右边能看到 36 个文件、2 条提交记录

> 如果提示 "This directory does not appear to be a Git repository"，说明选错文件夹了，确认选的是 `mooc-auto` 这一层。

## A4. 发布到 GitHub

1. 软件顶部有个蓝色按钮 **Publish repository**
2. 弹窗里：
   - **Name**：填 `mooc-helper`（这个名字就是仓库名，想改就改）
   - **Description**：随便写，比如 `在线课程学习数据采集与对账工具`
   - **Keep this code private**：**建议打勾**（私密仓库）
3. 点 **Publish repository**
4. 等几秒，完成。点顶部 **Repository → View on GitHub** 就能在浏览器里看到你的仓库

**到这里代码就上去了。**

## A5. 上传打包好的 exe（Release）

exe 有 58.8 MB，不能塞进代码仓库，要单独挂 Release：

1. 在浏览器打开你的仓库页面
2. 右侧找 **Releases**，点 **Create a new release**
3. **Choose a tag** 输入 `v1.0.0`，点下面出现的 **Create new tag: v1.0.0 on publish**
4. **Release title** 填 `v1.0.0 首个版本`
5. 找到 **Attach binaries by dropping them here** 那个框，把

```
C:\Users\Administrator\Documents\deepseek-harness\default-workspace\mooc-auto\挂课宝-便携版.zip
```

从文件夹直接拖进去，等上传完（几十秒）

6. 点绿色 **Publish release**

别人点开你的 Release 页面就能下载 zip，解压双击用。

---

# 路线 B：命令行（会敲命令的话更快）

## B1. 注册账号

同 A1。

## B2. 建空仓库

1. 打开 <https://github.com/new>
2. **Repository name** 填 `mooc-helper`
3. 选 **Private**
4. **不要**勾 "Add a README file"（会和本地冲突）
5. 点 **Create repository**
6. 建好后页面会显示一个地址，复制它，形如：

```
https://github.com/你的用户名/mooc-helper.git
```

## B3. 推送

按 `Win + X`，选 **终端** 或 **Windows PowerShell**，粘贴：

```powershell
cd C:\Users\Administrator\Documents\deepseek-harness\default-workspace\mooc-auto
git remote add origin https://github.com/你的用户名/mooc-helper.git
git push -u origin main
```

**把地址里的 `你的用户名` 换成你真实的用户名。**

## B4. 会弹窗要你登录

第一次推会弹出 GitHub 登录窗口 → 点 **Sign in with your browser** → 浏览器里点 **Authorize** → 回到终端，推送自动继续。

看到这样的输出就成功了：

```
Enumerating objects: 45, done.
Writing objects: 100% (45/45), 8.12 KiB
To https://github.com/xxx/mooc-helper.git
 * [new branch]      main -> main
```

## B5. 上传 exe

同 A5 的步骤。

---

# 常见坑

| 现象 | 原因 | 怎么办 |
|---|---|---|
| `fatal: remote origin already exists` | 之前加过远程地址 | `git remote set-url origin 新地址` |
| `Authentication failed` | 用了账号密码 | GitHub 早就不支持密码推送，走 B4 的浏览器授权 |
| `Failed to connect to github.com` | 网络不通 | 换个网络/时段，或先解决访问问题 |
| 弹窗授权后终端没反应 | 授权超时 | 重新跑一次 `git push -u origin main` |
| 仓库里看到 `state/` 文件夹 | .gitignore 没生效 | 告诉我，我帮你清 |

---

# 上传完怎么检查

浏览器打开 `https://github.com/你的用户名/mooc-helper`，确认：

- [ ] 首页能渲染出 README（有界面截图）
- [ ] 文件列表里**没有** `state`、`ui_config.json`、`dist`、`.zip`
- [ ] 有 2 条提交记录
- [ ] Releases 页面能下载到 `挂课宝-便携版.zip`

第一条最重要——**`state/account.json` 里是你的登录凭证，绝对不能出现在公开仓库里**。已经配了 .gitignore，正常不会传上去。
