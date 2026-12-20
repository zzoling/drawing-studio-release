# GCP OAuth 手把手配置指南（从零到跑通）

本指南帮助你在无需公网域名或第三方代理的前提下，使用自己的 Google Cloud（GCP）免费项目创建 OAuth 桌面应用凭证，并在 Drawing Studio 中独立绑定 **Google Colab 算力账号** 与 **Google Drive 模型/图库存储账号**。

> **重要提示**：GCP 项目只需要创建**一次**（即使有多个 Colab 备用号与单独的 Drive 存储号，也全都可以共用同一个 `client_secret_*.json`）。

---

## 第一步：创建或选择 Google Cloud 项目

1. 打开 Google Cloud 新建项目页面（直跳链接）：
   - 👉 [创建 Google Cloud 项目](https://console.cloud.google.com/projectcreate)
2. 项目名称可填例如 `drawing-studio-oauth`，组织保持默认 **无组织 (No organization)** 即可，点击 **创建 (Create)**。
3. 创建完成后确认页面左上角已选中你新建的项目。

---

## 第二步：启用 Google Drive API

不开启此 API 的话，后续扫描模型与归档原图会报 `Access Not Configured / 403`：

1. 打开 Drive API 页面（直跳链接）：
   - 👉 [启用 Google Drive API](https://console.cloud.google.com/apis/library/drive.googleapis.com)
2. 确认左上角仍为你刚创建的项目，点击蓝色 **启用 (Enable)** 按钮。

---

## 第三步：配置 OAuth 同意屏幕并添加「测试用户」（关键避坑！）

GCP 新项目在 **外部（External）+ 测试中（Testing）** 模式下，**只有明确加入「测试用户」列表的 Gmail 才能完成授权登录**。

1. 打开 Google Auth Platform「目标对象 / Audience」页面（直跳链接）：
   - 👉 [OAuth 目标对象 / 测试用户](https://console.cloud.google.com/auth/audience)
   - （经典控制台入口：[OAuth consent screen](https://console.cloud.google.com/apis/credentials/consent)）
2. 若尚未配置同意屏幕（首次进入会跳转到 Branding / Overview）：
   - 应用名称填写 `Drawing Studio`；
   - 用户支持邮箱 & 开发者联系邮箱填写你自己的 Gmail；
   - 目标对象（Audience / User Type）选择 **外部 (External)**。
3. 回到 **目标对象 (Audience)** 页面，在 **测试用户 (Test users)** 下方点击 **+ Add users（添加用户）**：
   - **把你要用于 Colab 的所有 Gmail 邮箱（主号、备用号）和用于 Google Drive 存储的 Gmail 邮箱全部添加进去并保存！**
   - 否则登录授权时会遇到 **`403: access_denied`（「应用未完成 Google 验证」）**。

> **关于 Testing 模式 7 天过期说明**：GCP 未发布验证的「Testing」应用下，签发的 `refresh_token` 默认有效期为 **7 天**。详细机制、报错识别、一键重新授权流程以及切向正式/持续使用方案见下文专门章节 👉 [Testing 模式 7 天 Refresh Token 过期机制与处理](#testing-模式-7-天-refresh-token-过期机制与处理)。

---

## 第四步：创建「桌面应用（Desktop app）」OAuth 客户端并下载 JSON

Drawing Studio 默认使用带 `S256` PKCE 的「手动复制授权码」流程，不需要公网域名，也不用配置 HTTPS 回调：

1. 打开创建客户端页面（直跳链接）：
   - 👉 [创建 OAuth 客户端 ID](https://console.cloud.google.com/auth/clients/create)
   - （查看已有凭证列表：[API 与服务 → 凭据](https://console.cloud.google.com/apis/credentials)）
2. **应用类型 (Application type)** 选择：**桌面应用 (Desktop app)**。
   - *注：仅当你打算在带有 HTTPS 域名的 VPS 上使用「同源弹窗回调 (Web)」时，才改选「Web 应用」并填写界面提示的 `/api/oauth/colab/callback` 与 `/api/oauth/drive/callback`。大多数本地 Windows / Mac / Linux / 手机 / Termux / Docker 用户直接使用 **桌面应用** 即可。*
3. 名称保持默认或填 `Drawing Studio Desktop`，点击 **创建 (Create)**。
4. 在弹出窗口点击 **下载 JSON (Download JSON)**，保存文件（文件名通常类似 `client_secret_123456-xxxx.apps.googleusercontent.com.json`）。

---

## 第五步：回到 Drawing Studio 完成授权并初始化 Drive 目录

1. 登录 Drawing Studio 网页端，点击右上角 **设置（齿轮） → 账号授权（Google Colab / Google Drive）**。
2. （可选，如在本机终端需要代理访问 Google）确认运行环境已设置代理，或在设置内配置代理（详见下方或启动脚本 `-Proxy` 参数）。
3. 分别展开 **Google Colab（算力账号）** 与 **Google Drive（存储账号）** 卡片中的 **手动复制授权码 (PKCE)**：
   - 点击 **读取 `client_secret.json`**，选中刚下载的 `client_secret_*.json`（两个账号可用同一个文件）；
   - 点击 **1. 生成 PKCE 授权链接** → 在新标签页打开链接 → 登录对应的 Google 账号并点击「继续 / 允许」；
   - Google 最后会跳转到一个 `http://127.0.0.1:...` 地址并提示浏览器无法访问此网站——**这是完全正常的 PKCE 回环拦截！**
   - 直接复制浏览器地址栏里的完整 URL（包含 `?code=...`）或 `code` 参数，粘贴回面板第 2 步框内并点击 **2. 交换令牌并保存**；
   - 点击 **测试连通性**，确认能看到你的邮箱、可用 GPU 列表 / CU 额度以及 Drive 状态即可。
4. 切换到顶部 **模型** 页面，点击右上角 **扫描新模型**：
   - 首次扫描会自动在你的 Google Drive 根目录创建完整结构：
     `DrawingStudio/models/{checkpoints,loras,vae,diffusion_models,text_encoders,seedvr2,vfi_models,...}`、`workflows/`、`outputs/projects/`。
   - 之后只需要把下载好的公开模型上传到对应的 Drive 子目录，再点一次 **扫描新模型** 即可在工作台选中生图！

---

## Testing 模式 7 天 Refresh Token 过期机制与处理

### 1. 为什么会 7 天失效？

在 Google Cloud（GCP）中，对于**普通个人 Gmail（无 Google Workspace 组织）**，OAuth 同意屏幕只能选择 **外部 (External)**。新创建的外部应用默认处于 **测试中 (Testing)** 发布状态，Google 对此模式施加了平台级硬限制：

- 任何签发出的 `refresh_token` 均会在 **7 天（168 小时）后自动失效**，无论期间是否持续活跃使用；
- 失效后无法静默续签 `access_token`，必须由用户重新走一次授权确认流程；
- **重要**：Token 过期**仅影响 API 凭证**，绝不会删除或损坏 Google Drive 中的任何模型、工作流或图库作品，也无需重新创建 GCP 项目或重新下载 `client_secret_*.json`。

### 2. 遇到 `401 / invalid_grant` 如何快速识别？

当 Colab 账号或 Drive 账号的 `refresh_token` 满 7 天过期（或在 Google 账号安全页被手动撤销）时，通常会出现以下典型现象：

- **界面报错信息**：日志、弹窗或接口返回中包含 `invalid_grant`、`Token has been expired or revoked`、`401 Unauthorized`、`刷新 Google 访问令牌失败` 等关键字；
- **具体表现**：
  - **Colab 槽位过期**：启动 GPU、刷新 CU 额度或拉取可用机型时失败，提示授权失效或 `401`；多账号槽位下仅到期那个槽位报错，其他未到期槽位仍可正常使用；
  - **Drive 账号过期**：扫描新模型、同步权重、上传归档或回源下载原图时失败并提示凭证失效；
- **快速自检**：进入 **设置 → 账号授权（Google Colab / Google Drive）**，点击对应卡片的 **测试连通性**，若返回 `invalid_grant` / `401` 即可确认属于 Token 过期。

### 3. 一键重新授权续期步骤（约 10 秒）

不需要解绑重建，也不用重新导出 `client_secret_*.json`（系统已记住原有 `client_id` / `client_secret`，也可直接重新选中本地备份文件）：

1. 进入 Drawing Studio 右上角 **设置（齿轮） → 账号授权（Google Colab / Google Drive）**；
2. 定位到已过期的 **Google Colab（算力账号）** 对应槽位或 **Google Drive（存储账号）** 卡片；
3. 点击 **重新授权 / 换号** 展开向导，在 **手动复制授权码 (PKCE)** 标签下点击 **1. 生成 PKCE 授权链接**（若使用带 HTTPS 域名的同源回调模式，切到 **同源弹窗回调 (Web)** 并点击 **弹窗打开 Google 授权**）；
4. 在打开的 Google 页面选择**同一个对应 Gmail 账号**，点击「继续 / 允许」；
5. 若使用 PKCE 模式，复制跳转后 `http://127.0.0.1:...` 地址栏的完整 URL 贴回第 2 步输入框并点击 **2. 交换令牌并保存**；
6. 点击 **测试连通性** 确认返回正常邮箱与额度/目录状态，即可立刻恢复使用并开启新的 7 天周期。

### 4. 如何切到正式 / 持续使用方案（告别 7 天过期）

如果你希望减少或消除每 7 天重新授权一次的维护成本，可根据自身账号类型权衡以下三种方案：

| 方案 | 适用人群 | 优缺点与注意事项 |
| :--- | :--- | :--- |
| **方案 A：保持 Testing 模式 + 按需 10 秒续期（个人默认推荐）** | 绝大多数个人 Gmail 用户 | **零审核门槛、完全免费**；仅需每 7 天点击一次重新授权。最简单稳妥，适合中低频个人创作。 |
| **方案 B：在 GCP 将应用切为「正式版 (In Production)」** | 仅自用的个人 Gmail 用户 | 在 [OAuth 目标对象页](https://console.cloud.google.com/auth/audience) 点击 **发布应用 (Publish app)** 后，`refresh_token` 不再受 7 天硬过期限制，且不再受测试用户名单（Test users）限制。<br>**注意**：由于本项目申请了敏感/受限的 Drive 权限，未提交 Google 官方安全审计（Verification）前，登录授权时会多出一步「Google 尚未验证此应用 → 高级 → 转至 Drawing Studio（不安全）」确认页，且未验证应用存在**累计授权用户数上限（100 人）**（个人 1～几个号自用不受影响）；请勿公开分享你的 `client_secret` 给陌生人。 |
| **方案 C：Google Workspace 组织「内部 (Internal)」应用** | 拥有 Google Workspace 企业/教育域名的用户 | 若你的 Colab 与 Drive 账号均归属同一 Workspace 组织，将目标对象设为 **内部 (Internal)** 后，免 Google 外部审核且 `refresh_token` 长期有效。但个人 `@gmail.com` 账号无法加入内部应用。 |

---

## 常见报错速查表

| 报错现象 | 原因 | 解决方法 |
| :--- | :--- | :--- |
| `403: access_denied` / 应用未完成验证 | 当前登录的 Gmail 没加进 GCP「测试用户」 | 打开 [OAuth 目标对象页](https://console.cloud.google.com/auth/audience)，把该 Gmail（Colab 号 & Drive 号都要）加入 Test users 后重试 |
| `127.0.0.1` 拒绝连接 / 网页打不开 | OAuth 桌面应用 PKCE 授权成功后的正常本地回环跳转 | 不要关页面，直接全选复制浏览器地址栏整串 URL 贴回 Drawing Studio 第 2 步输入框 |
| `redirect_uri_mismatch` | Client 类型错选成了配置了固定 URI 的「Web 应用」 | 新建一个 **桌面应用 (Desktop app)** 客户端并重新下载 `client_secret_*.json` |
| `invalid_grant` / `Token has been expired or revoked` | Testing 模式下 `refresh_token` 满 7 天过期或手动撤销了权限 | 在 Drawing Studio **设置 → 账号授权（Google Colab / Google Drive）** 点击 **重新授权 / 换号** 重新完成一次授权即可 |
| 生成链接/换取 Token 超时 | 本机访问 `oauth2.googleapis.com` 需要代理 | 在终端/启动脚本配置 `HTTP_PROXY` / `HTTPS_PROXY`（Windows 见 `ops\start-windows.bat` 说明） |
