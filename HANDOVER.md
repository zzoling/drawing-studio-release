# Drawing Studio (`v1.1.2`) 源码与架构交接文档

本文档面向接手维护、二次开发或独立部署 **Drawing Studio** 的工程师，基于 `v1.1.2` 公开版源码（含 `zzoling/drawing-studio-release` 治理与 CI 门禁基线）编写，所有路由、字段、模块职责、工作流清单与约束条件均与当前源码逐一对应。

---

## 1. 版本基线与演进历史

- **源码基线版本**：`1.1.2`（`backend/main.py` 中的 `FastAPI(..., version='1.1.2')`、`GET /api/health` 返回 `{"ok": true, "version": "1.1.2"}`、`web/package.json` 版本号 `1.1.2`、`compose.yaml` 镜像标签 `drawing-studio:1.1.2`、`android/app/build.gradle` `versionCode 10102` / `versionName "1.1.2"`）。
- **CI 门禁与交付支持边界（`zzoling/drawing-studio-release` 治理基线）**：
  - **自动化 CI 门禁（[.github/workflows/ci.yml](./.github/workflows/ci.yml)）**：触发于 `push` 到 `main`、针对 `main` 的 `pull_request` 及 `workflow_dispatch`，采用最小权限 `permissions: contents: read`、PR 维度 `concurrency` 取消机制（`main` 连续推送不互相取消）与 `timeout-minutes: 20` 超时保护，自动运行 3 个核心 CI Job（如需硬阻断合入，请在仓库 `Settings → Branches` 为 `main` 开启分支保护并将这 3 个 Job 设为 Required checks）：`backend-tests`（Ubuntu + Python 3.12 + `ffmpeg` + [.github/requirements-ci.txt](./.github/requirements-ci.txt) 全量 `python -m unittest discover -s backend -t . -p "test_*.py" -v`）、`frontend-tests-and-build`（Ubuntu + Node 20 + `npm ci` + `node --test src/*.test.js` + `npm run build`）与 `docker-validate`（`docker compose config -q` + `Dockerfile` 在 `linux/amd64` 下的 Buildx 构建校验，配合 [.dockerignore](./.dockerignore) 隔离 `data/` 与 `config/` 凭据）。
  - **交付矩阵收敛**：明确划分 **一级官方主推（Tier-1 Supported）**（`Docker Compose`——CI 校验 `linux/amd64`、`linux/arm64` 依赖官方多架构基础镜像；与 `Android 一体化 APK`——预构建包由上游 Release 提供，本 fork CI 暂不构建/验证 APK）与 **社区维护（Community-Maintained，非发版阻断项）**（Windows `.bat/.ps1`、macOS `.command`、Android Termux 脚本；`ops/` 历史脚本全部保留可用）。
  - **风险透明化**：在 [README.md](./README.md)、[README_EN.md](./README_EN.md) 与 [docs/OAUTH_SETUP.md](./docs/OAUTH_SETUP.md) 明确披露 Google Colab 非官方控制通道/多账号切换 ToS 风险，以及 GCP OAuth Testing 模式 Refresh Token 7 天过期识别与续期/切换正式方案指引。
- **`1.1.1` → `1.1.2` 核心变更（OpenAI Responses API、LLM 传输加固、会话持久化与 Issues #17–#20）**：
  - **OpenAI Responses API 与能力元数据兼容（Issue #18）**：[backend/main.py](./backend/main.py) 在 `/v1/*` 与 `/api/llm/v1/*` 全面接入 `POST /v1/responses`、`POST /v1/responses/input_tokens` 与 `GET /v1/models/{model_id}`（补充 `capabilities` / `supported_parameters` / `supported_reasoning_efforts` 能力元数据），支持单模型别名兜底重写及跨 `llama.cpp` / `ninfer` 引擎的 `reasoning` 字段安全清洗；
  - **LLM 传输层抗超限与长上下文保活（Issue #19）**：[backend/llm_runtime.py](./backend/llm_runtime.py) 对 `>= 4 KiB` 代理载荷启用 `zlib` 压缩、超过 `1.5 MB` 自动分片暂存远端临时文件并在结束后清理（突破 Jupyter/Tornado WS 帧上限），流式长上下文 Prefill 期间每 `15s` 发送 `: keep-alive` SSE 心跳，并完善 `_StreamBody.aclose()` 资源释放；
  - **SQLite 会话持久化、异步 `scrypt` 与底层稳定性（Issues #17 / #20）**：[backend/auth.py](./backend/auth.py) 将登录会话持久化至 SQLite `records(kind='sessions')`（服务重启后保持登录态，支持 `revoke_session` / `invalidate_sessions`），新增 `password_hash_async` / `login_async` 避免阻塞事件循环，登录限流 `429` 返回标准 `Retry-After` 头；[backend/drive.py](./backend/drive.py) 复用 `httpx.AsyncClient` 连接池并加入下载偏移预检；[backend/cu_accounting.py](./backend/cu_accounting.py) 容错未绑定对端与非数值余额；修复 Windows 缺失 `os.WNOHANG` 僵尸进程回收；前端 [App.jsx](./web/src/App.jsx) / [ui.jsx](./web/src/ui.jsx) / [OAuthPanel.jsx](./web/src/components/OAuthPanel.jsx) 增加工作台级 `ErrorBoundary`、Modal 可见焦点过滤与多账号 `account_id` 弹窗回调守卫；[ops/start-windows.ps1](./ops/start-windows.ps1) 升级为前台子进程托管与 `NO_PROXY` 合并；新增 [backend/test_v112_issues.py](./backend/test_v112_issues.py) 与双语 README + 高清 Demo 截图。
- **`1.1.0` → `1.1.1` 核心变更（内存泄漏修复、PR #13 & Issues #10–#16）**：
  - **流式上传有界内存重构 + Fake-IP / 代理 DNS 修复（Issue #16）**：[backend/model_downloader.py](./backend/model_downloader.py) 将默认分片调为 8 MiB（`DRAWING_DOWNLOAD_CHUNK_MB` `[1, 32]` MiB）、单次预分配 `bytearray`/`memoryview` 复用缓冲区 + `_iter_memoryview_slices` 流式 PUT + 持久化 `httpx.AsyncClient` / `requests.Session` + `_trim_process_memory()`，彻底消除多 GB 上传期间原生堆碎片暴涨；同时在设置代理或 `resolve_dns=False` 时跳过本地 DNS 校验，放行域名解析到 `198.18.0.0/15`（TUN Fake-IP）并保留字面私有 IP 拦截；
  - **PR #13 & NInfer 架构校验 & LLM Keep-Alive WebSocket 池（Issues #11.1 / #14 / #15）**：同步 `SPK1337` 新文件名与 SHA-256（含自动迁移），新增 `validate_ninfer_gpu_compatibility()` 阻止架构错配；[backend/llm_runtime.py](./backend/llm_runtime.py) 将内核 HTTP 操作移出 `_proxy_pool_lock`、升级长连接 WS 池与就绪预热、加入发送前单次重试、修复 `open_stream()` EOF 取消竞态并复用空闲槽位读取日志；
  - **后端并发与安全加固（Issues #10 / #11）**：延后 `CuLedger` 会话至分配 `endpoint` 后绑定并清理未落成 0 CU 记录、`_alive()` 自动回收 Linux `Z` 僵尸进程、`Drive.download()` 增加路径锁与 `HTTP 416` 重试、`/api/events` 有界队列（256）；补充 `/comfy/ws` 同源 Origin 校验（4403）、改密注销旧会话、登录按 IP 限流（429）、`ALLOWED_GOOGLE_TOKEN_URIS` / ISO 8601 `parse_expires_at()` 及 `WRITABLE_SETTINGS_FIELDS` 白名单；
  - **前端样式/交互与 Windows 脚本修复（Issue #12）**：补全 `--accent`/`--ink`/`--radius` 与进度条样式、降低 `.global-task-float` `z-index`、完善 `LlmStudio` IME 防误发/多段 `<think>`/Abort/401/卸载中止、`HelpTip`/`Modal` 栈/`OAuthPanel` 弹窗源校验、跨平台 `build:demo`，以及 [ops/start-windows.ps1](./ops/start-windows.ps1) `NO_PROXY`、`requirements.txt` 哈希增量安装与前台初始密码输出；新增 [backend/test_v111_fixes.py](./backend/test_v111_fixes.py)。
- **`1.0.49` → `1.1.0` 核心变更**：
  - **全场景模型一键直下 Google Drive**：新增 [backend/model_catalog.py](./backend/model_catalog.py)（公开模型目录、9 套资源包、`SEEDVR2_MODELS`、`rife49.pth`、Qwen4 NInfer 与 Essay Humanizer v2.0、工作流缺模解析与 URL 识别）与 [backend/model_downloader.py](./backend/model_downloader.py)（`DriveModelDownloader` 支持 `server` 16 MiB 零本地落盘流式上传 0 CU、`colab` 机房高速中转与 `auto` 路由，具备重定向 SSRF 防护、精确字节 SHA-256 校验、去重与 SQLite 注册）；[backend/drive.py](./backend/drive.py) 扩展 `'llm'` 分类与 `.ninfer` 扩展名并支持分段 Resumable 上传；[backend/main.py](./backend/main.py) 暴露 `/api/models/catalog`、`/api/models/workflow-missing/{workflow_id}` 与 `/api/models/downloads*`；前端在 [Models.jsx](./web/src/pages/Models.jsx)（3 标签下载弹窗）、[Draw.jsx](./web/src/pages/Draw.jsx)（缺模横幅一键补齐）及 [LlmStudio.jsx](./web/src/pages/LlmStudio.jsx) 联动支持，并补充 [ops/download_models.py](./ops/download_models.py) 独立 CLI；
  - **Qwen4 L4 256K / G4 512K 双引擎 LLM 部署与线上热修复合入**：升级 [colab/llm_bootstrap.py](./colab/llm_bootstrap.py) 与 [backend/llm_runtime.py](./backend/llm_runtime.py) 为 `llama_cpp` + `ninfer` 双引擎（支持 L4 `SPK1337/Qwen4-35B-A3B-Uncensored-Unsloth-NInfer-v3` 与 G4 `Gabt123/Qwen4-35B-A3B-Heretic-NVFP4-NInfer-V3` `AllowA4`、`ctx_size <= 524288`、`f16`/`q8_0`/`q4_0`/`int8`/`fp8`/`nvfp4` KV Cache、`high_ram`、Drive 缓存优先拉取与可选 `frpc` 隧道）；合并线上 `'error'` 状态自愈、`_proxy_sem` 信号量防泄漏、`DELETE /api/kernels/{kid}` 内核清理与 [colab/bootstrap.py](./colab/bootstrap.py) `comfy_ref` 空值保护；暴露 `GET /api/llm/deploy-script` 与纯标准库 CLI [ops/deploy_llm.py](./ops/deploy_llm.py)；
  - **Essay Humanizer v2.0（`HiggsQi/essay-humanizer`）集成**：新增 `essay-humanizer-v2-4b-grpo-q8`（`4.61 GB`，T4/8G 可跑）与 `essay-humanizer-v2-9b-grpo-q4`（`5.83 GB`）预设，并在 [web/src/llmState.js](./web/src/llmState.js) 与 [LlmStudio.jsx](./web/src/pages/LlmStudio.jsx) 加入 Mode 1（`temp=0.65`）与 Mode 2（GB/T 6447，`temp=0.55`、`top_p=0.92`、`repeat_penalty=1.05`）一键快捷改写栏；新增 [backend/test_v110_features.py](./backend/test_v110_features.py) 与扩展后的 `web/src/llmState.test.js`。
- **`1.0.48` → `1.0.49` 核心变更**：
  - **GPU 已就绪模型置顶排序（Issue #3 追评）**：在 [web/src/taskData.js](./web/src/taskData.js) 新增 `sortModelsReadyFirst()` 并接入 [Models.jsx](./web/src/pages/Models.jsx) 筛选结果，将已同步就绪（`ready`）的模型稳定置顶，其后依次为下载/校验中、排队同步中与仅 Drive 模型；
  - **关掉 G4 / H100 高内存开关 + A100 High-RAM 80 GB 显存（Issue #7 追评）**：在 [backend/runtime.py](./backend/runtime.py) 与 [web/src/machineState.js](./web/src/machineState.js) 抽出 `HIGH_RAM_FIXED_GPUS`（`{'L4', 'G4', 'H100', 'V5E1', 'V6E1'}`）与 `effective_gpu_vram_gb` / `effectiveGpuVramGb`（`A100` 开启 High-RAM 时按 `80 GB` 显存计算），[Machine.jsx](./web/src/pages/Machine.jsx) 与 [backend/main.py](./backend/main.py) 锁定固定高内存机型开关并保留用户原有 `high_ram` 偏好；
  - **源码 `workflows/*.json` 启动增量同步 + 一键同步按钮（Issue #8）**：在 [backend/workflows.py](./backend/workflows.py) 新增 `WorkflowStore.sync_bundled()`，并于 [backend/main.py](./backend/main.py) `lifespan()` 启动时自动将缺失官方预设（如 `anima-base`）增量写入 `data/workflows/`（绝不覆盖用户自定义修改），同时暴露幂等接口 `POST /api/workflows/sync-defaults` 与 [Models.jsx](./web/src/pages/Models.jsx)「同步官方预设」按钮；
  - **Windows `.bat` CRLF 换行 + `.gitattributes` + PowerShell 5.1 兼容（Issue #9）**：新增 [.gitattributes](./.gitattributes) 强制 `*.bat` / `*.cmd` / `*.ps1` 使用 `eol=crlf`，将 [ops/start-windows.bat](./ops/start-windows.bat) 规范为无 BOM 严格 CRLF，[ops/start-windows.ps1](./ops/start-windows.ps1) 保持 UTF-8 BOM + 严格 CRLF 并在所有外部原生命令（Python 探测、`.venv` 创建、依赖检测、`pip install`、`uvicorn` 启动）前后切换 `$ErrorActionPreference = "Continue"` 配合 `$LASTEXITCODE` 判断；新增 [backend/test_issues_8_9.py](./backend/test_issues_8_9.py) 与前端回归用例。
- **`1.0.47` → `1.0.48` 核心变更**：
  - **独立子进程模型同步 + `start` 超时幂等重试 + 生图前缺模拦截与自动提交（Issue #3 追评）**：在 [backend/comfy.py](./backend/comfy.py) 新增 `SYNC_SUBPROCESS_BOOTSTRAP` 并改造 `SYNC_CONTROL`，将 Drive → GPU 下载工作器彻底隔离到独立 `subprocess.Popen` 子进程（通过受保护的临时目录 `status_<job_id>.json` / `lease_<job_id>.txt` / `cancel_<job_id>.flag` 通信、`stdin` 管道传入凭证不落盘、`start` 按 `path + fingerprint` 幂等重连），同时 `Comfy.sync_model()` 支持最多 `3` 次 `start` 瞬态超时重试与 `6` 次 `poll` 重试；在前端 [web/src/taskData.js](./web/src/taskData.js) 新增 `collectMissingWorkflowModels()`，并在 [Draw.jsx](./web/src/pages/Draw.jsx)、[Models.jsx](./web/src/pages/Models.jsx) 与 [App.jsx](./web/src/App.jsx) 实现点「生成」前置缺模检查弹窗、一键送入「模型」页队列（活动下载置顶 + 明确标记「待下载 / 排队中」）、内联预同步按钮以及全部就绪后自动触发本次生成；
  - **Windows UTF-8 编码兼容（Issue #5 追评）**：[ops/start-windows.bat](./ops/start-windows.bat) 与 [ops/start-windows.ps1](./ops/start-windows.ps1) 注入 `PYTHONUTF8=1`，并将 [runtime.py](./backend/runtime.py)、[main.py](./backend/main.py)、[gallery.py](./backend/gallery.py)、[drive.py](./backend/drive.py) 与 [comfy.py](./backend/comfy.py) 中文本读写补全显式 `encoding='utf-8'`；
  - **预设工作流分类分级、H3 三排快捷矩阵与就绪筛选（Issue #6）**：在 [taskData.js](./web/src/taskData.js) 新增 `h3VariantMeta()` / `findH3Workflow()` / `getH3Availability()` / `inspectWorkflowModels()` / `groupWorkflowsByBase()` / `workflowSupportsLora()`，修复 Ref2V BF16 工作流高亮误判，并在 [Draw.jsx](./web/src/pages/Draw.jsx) 呈现 **路线 × 精度 × 档位（8步极速 / 20步高质 / 8步+1.2×精修）** 3 排矩阵（不支持项自动置灰），放开 `moss-base` / `moss-sft` / `anima-base` 的自由叠 LoRA；[Pickers.jsx](./web/src/components/Pickers.jsx) `WorkflowPicker` 顶部增加「只看已就绪」过滤、细化缺模状态胶囊（如「底模就绪 · 缺 1 LoRA」），并按底模折叠归纳衍生 LoRA 预设；
  - **算力开关、顶栏去重与生态体验（Issue #7 全 5 项）**：后端 `Runtime.reserve_start()` / `start()` 与 `/api/runtime/start` 完整接收与持久化 `high_ram`，前端 [Machine.jsx](./web/src/pages/Machine.jsx) 暴露「启用高内存（High-RAM）」开关（自动排除已默认高内存的 `L4` / `V5E1` / `V6E1`）并修正隧道断开的计费警告文案；[App.jsx](./web/src/App.jsx) 左侧主导航移除重复的「大模型」并明确右上角胶囊标识 `LLM ·` / `绘图 ·`；新增纯净基础预设 [workflows/anima-base.json](./workflows/anima-base.json)（总计 31 个公开预置工作流 / 39 个总工作流）；在 [Settings.jsx](./web/src/pages/Settings.jsx) 与 [README.md](./README.md) 补充本地 Coding Agent 接入引导并在 [App.jsx](./web/src/App.jsx) 增加全局可折叠 SSE 悬浮任务进度条（`.global-task-float`）。
- **`1.0.46` → `1.0.47` 核心变更**：
  - **LLM Studio 独立 Colab 大模型工作台**：新增 `backend/llm_runtime.py`（`LlmRuntime`）、`colab/llm_bootstrap.py`、前端 `web/src/pages/LlmStudio.jsx` 与 `web/src/llmState.js`，支持按独立 Colab 账号/卡型一键部署量化 `llama-server`，内置预设、Think 内容拆分展示、OpenAI 兼容接口（`/v1/models`、`/v1/chat/completions`、`/api/llm/v1/*`）与生图/大模型跨运行时端点隔离保护；
  - **独立分账 CU 算力账本**：新增 `backend/cu_accounting.py`（`CuLedger`）及 `/api/cu/summary`、`/api/cu/reset-totals` 路由，拆分统计生图（`image`）与大模型（`llm`）会话耗电速率与累计消耗；
  - **修复 Issue #2（弹窗卡片纵向压扁）**：为 `web/src/styles.css` 中 `.picker-card` 和 `.picker-item` 补上 `flex-shrink: 0`，避免长列表下工作流/底模卡片被压缩截断；
  - **修复 Issue #3（高速并行模型同步、抗超时、状态一致性与进度可视）**：升级 `backend/comfy.py` `SYNC_WORKER` 为最多 6 路并发 HTTP `Range` (`206`) 分段断点续传（兼容旧 `.part` 迁移与 `200` 回退、420s 租约、`SyncPollTimeoutError` 控制通道连续 4 次瞬态超时重试）；在 `backend/main.py` 增加 `_reset_gpu_model_states()` 于关机/重置/超时自动关机/切换 `endpoint` 时清理残留 `ready` 状态；在 `backend/tasks.py` 与前端 `Draw.jsx`/`Tasks.jsx`/`ui.jsx`/`taskData.js` 保留失败/取消同步字节数并在绘制页展示实时同步进度条；
  - **修复 Issue #4（未入库工作流准确报错与扫描自动建目录）**：在 `backend/workflows.py` 标记 `unindexed: True`，在 `Tasks._sync()`、[backend/main.py](./backend/main.py) 与 [backend/comfy.py](./backend/comfy.py) 提前拦截未入库模型（杜绝写入空白幽灵模型卡与误报 `Drive文件ID无效`），并在 `Drive.scan(init_if_missing=True)` 自动初始化 `DrawingStudio/models/` 目录、`POST /api/models/scan` 自动清理旧幽灵卡、`web/src/pages/Draw.jsx` 提示未入库模型；
  - **修复 Issue #5（Windows 兼容、单测闭环与 GCP OAuth 配置指引）**：将 `backend/database.py` 的 `Database.connect()` 改为 `@contextmanager` 在 `finally:` 显式 `close()`（修复 Windows 下 25 处 `WinError 32`），在 `backend/test_oauth_flow.py` 放开 Windows NTFS 权限位差异，新增 [docs/OAUTH_SETUP.md](./docs/OAUTH_SETUP.md)、[OAuthPanel.jsx](./web/src/components/OAuthPanel.jsx) GCP 直跳链接及 [ops/start-windows.bat](./ops/start-windows.bat) / [ops/start-windows.ps1](./ops/start-windows.ps1)。
- **`1.0.45` → `1.0.46` 核心变更**：
  - **一体化独立全栈 Android APK（Chaquopy 17.2.0 + 前台服务）**：在 `android/` 集成 Python 3.12 + 纯 Python `pydantic==1.10.27` + `fastapi==0.115.14` + `uvicorn==0.34.0` + `Pillow==11.0.0`、`StudioServerService`（Android 前台服务保活、初次启动自动解压 `web/dist/` 并向 `DATA/workflows/` 种子预置 30 个公开工作流）与 `android/app/src/main/python/android_server.py`（后台线程启动 + `MediaMetadataRetriever` 视频缩略图与抽帧原生桥接）。`backend/main.py` 与 `backend/runtime.py` 支持 `DRAWING_ROOT` / `DRAWING_WEB_DIST` 环境变量及 `.webmanifest` MIME 映射，`backend/gallery.py` 支持无 `ffmpeg` 环境预览钩子与兜底缩略图；`MainActivity.java` 默认内置全栈模式（含局域网开关、本机初始密码一键填入、模式切换与外置浏览器 OAuth）。
  - **Termux 纯 Python 极速安装与一键脚本**：`requirements-termux.txt` 固定纯 Python `pydantic==1.10.27` 彻底绕过 Rust/`pydantic-core` 编译；新增 `ops/termux-oneclick.sh`（支持 `curl ... | bash` 全自动部署）与仓库/压缩包根目录 `run-termux.sh` + 独立中文说明 `.txt`。
  - **回归测试**：新增 `backend/test_android_embedded.py` 验证后台线程 Uvicorn 启动、工作流首次种子注入防覆盖与 `Gallery.video_preview` 无 ffmpeg 兜底逻辑。
- **`1.0.44` → `1.0.45` 核心变更**：
  - **动态 Colab 多账号槽位管理**：在 `backend/oauth_flow.py` 与 `backend/main.py` 移除历史硬编码账号限制，新增 `GET/POST /api/oauth/colab/accounts`、`DELETE /api/oauth/colab/accounts/{account_id}`、`POST /api/oauth/colab/active`（同时兼容历史 `colab-account3.json` 文件）；修复 `start_runtime()` 并发 409 冲突前过早覆盖 `active_colab_account` 的竞态缺陷；在 `web/src/components/OAuthPanel.jsx`、`web/src/pages/Machine.jsx` 与 `demoApi.js` 实现槽位增删切换 UI 与离线模拟。
  - **原生自动排队抢卡与显存安全降级策略**：在 `backend/runtime.py` 引入 `waiting_for_capacity` 运行时态、`normalize_start_policy()`、`GPU_VRAM_GB`（含 `G4: 96`）显存映射、`single`（严格单卡不降级）与 `fallback`（按候选序 + `min_vram_gb` 下限轮询）策略；每轮探测前向 Colab `/tun/m/assignments` 核对远端活跃实例防重开孤儿；`DRAWING_CAPACITY_MAX_RETRIES` 默认保持 `0` 关闭，遇到 401/403/429 或配额耗尽立即终止；`idle_watchdog_tick` 跳过 `waiting_for_capacity`；`stop()` 支持秒级唤醒终止队列。前端 `Machine.jsx` 与 `machineState.js` 增加策略选择、倒计时横幅与「停止抢卡」按钮。
  - **SeedVR2 Full-HD 高清增强面板**：新增 `web/src/components/SeedVR2Panel.jsx`、`web/src/components/HelpTip.jsx`、`web/src/seedvr2Config.js` 与 `backend/test_seedvr2_full_hd.py`，提供 `full_hd` / `balanced` / `low_vram` 预设与完整参数交互文档。
  - **Android Termux 原生版、PWA 与独立 Android APK**：新增 `requirements-termux.txt`、`ops/install-termux.sh`、`ops/start-termux.sh`、`ops/termux-widget-start.sh`、`ops/README-TERMUX.md`；补充 `web/public/manifest.webmanifest` 与图标；新增 `android/` 纯 SDK Java/Gradle 工程（`com.tizenry.drawingstudio`）与 `web/src/api.js` / `Gallery.jsx` / `Settings.jsx` / `App.jsx` 的 `window.DrawingStudioAndroid` Bridge 适配。
- **`1.0.43` → `1.0.44` 核心变更**：
  - 修复 Issue #1 空闲自动关机误触发：在 `backend/runtime.py` 中记录并持久化每次实例的 `ready_at` / `last_activity`（热升级旧 `runtime.json` 时于 `status()` 自动回填），并在 `backend/main.py` 将 `idle_watchdog` 空闲计时严格锚定于 `>= ready_at`，接入模型同步与 `/comfy/` 代理活动，增加异步窗口竞态二次复核与 `require_ready=True` 停机保护。
  - 修复单次运行的 `persistent` / `temporary` 模式覆盖：`idle_watchdog`（`_effective_runtime_mode`）与前端机器页 `web/src/pages/Machine.jsx` 均优先遵循当前活跃实例的 `runtime.mode`，不再被全局 `settings.mode` 覆盖。
  - 增强停机可观测性：`Runtime.stop()` 与 `Runtime.reset()` 保留最近 180 条历史 `logs`，并持久化 `stop_trigger`、`stop_reason` 与 `stopped_at`，写入完整关机原因与阈值日志；新增 `backend/test_idle_watchdog.py` 10 项回归测试。
- **`1.0.42` → `1.0.43` 核心变更**：
  - 采用 **GNU AGPL-3.0** 开源协议，并在 [Dockerfile](./Dockerfile) 与 [Dockerfile.release](./Dockerfile.release) 镜像构建阶段嵌入 [LICENSE](./LICENSE)。
  - 新增完整的 **Google Colab & Google Drive 独立 OAuth2 授权后端（[backend/oauth_flow.py](./backend/oauth_flow.py)）与前端向导面板（[web/src/components/OAuthPanel.jsx](./web/src/components/OAuthPanel.jsx)）**，支持 PKCE 手动复制授权码、同源 HTTPS 弹窗回调、凭据 JSON 验证导入、实时连通性测试与一键解绑。
  - 新增零依赖交互式前端预览模式（GitHub Pages Demo，构建生产镜像时经 `__DEMO_MODE__` 编译期裁剪彻底移除）。
  - 新增原生多架构发行支持：`linux/amd64`、`linux/arm64`（ARM64 服务器与 Apple Silicon Mac Docker），以及 macOS 原生一键启动脚本 [ops/start-macos.command](./ops/start-macos.command)。
- **`1.0.41` → `1.0.42` 核心变更**：
  - 增强 Colab 运行时断连与算力释放判定（`backend/runtime.py` 增加 `_mark_disconnected()`、冻结 `disconnected_at` 时刻的 `uptime` 计算、清空过期 `memory_used`/`memory_total` 并避免轮询时产生重复断连日志）。
  - 抽出独立前端状态机辅助模块 `web/src/machineState.js` 与测试 `web/src/machineState.test.js`，在 `web/src/pages/Machine.jsx` 中清晰区分「运行时已断开 / 停止计费」与「运行中 / 启动中 / 待重置」状态。
- **`1.0.27` → `1.0.42` 演进里程碑**：
  - `1.0.30 - 1.0.31`：并发模型同步控制（全局 `asyncio.Semaphore(2)` 并发与取消保留 `.part`）、Colab 配额（CU 余额、烧钱速率、本次实际/预估消耗）、任务按媒体类型拆分耗时指标（排队/准备/推理/上传）。
  - `1.0.32 - 1.0.36`：Krea2 Turbo + MOSS Base 双采工作流、MOSS Image Base/SFT 分支与参数防呆、SeedVR2 视频超分参数校验、MOSS 可视化坐标排版编辑器（`MossLayoutModal`）、混合提示词批量解析器（`promptParser.js`）。
  - `1.0.37 - 1.0.39`：图库 SQLite 二级索引与轻量 DTO 分页（`gallery_index`）、Google Drive 项目文件夹管理（Scheme A）、归档后自动瘦身本地原图（`prune_local_after_archive`）、三层分级取图（`512×768` 缩略图 / `1600px` q=88 高清 WebP 预览 + 512 MB LRU / 原图回源 + 256 MB 异步 LRU）。
  - `1.0.40 - 1.0.41`：任务列表 SQLite 二级索引分页（`tasks_index`）、SSE 实时任务更新、Comfy `/prompt` 状态合并轮询与双端口并发防撞调度。
  - `1.0.42`：Colab 运行时回收断连状态识别、计费冻结与前端 `Machine` 视图状态机抽离。

---

## 2. 完整功能清单（按页面与子系统）

### 2.1 绘图工作台（`web/src/pages/Draw.jsx`）

1. **三场景工作模式切换**：
   - **图像生成（`image`）**：支持内置 SDXL / MOSS 自动构图，以及已导入的 MOSS Base / MOSS SFT / Krea2+MOSS 双采 / Anima / Illustrious 等 API 工作流；支持 `txt2img`、`img2img`、`inpaint`（含独立 `MaskEditorModal` 涂鸦蒙版绘制）、`hires` 潜空间重绘与串联精修（`upscale.mode`: `off` / `standard` / `latent` / `ai`）。
   - **视频生成（`video`）**：支持 MiniMax H3 的 3 条路线快捷切换（`keyframes` 路线 A 多关键帧 / `continue` 路线 B 尾段续写 / `ref` 参考图或文生视频）与精度切换（`BF16` vs `INT8`、8 步 Turbo vs 20 步高画质）。
   - **AI 精修（`refine`）**：快捷进入 `video-seedvr2` 视频 AI 精修或 `seedvr2` 单图 AI 精修。
2. **MOSS Base vs SFT 专属适配**：
   - 在 `moss-base` 与 `moss-sft` 配对工作流间提供一键切换芯片（`switchMossVariant`），自动重置对应的 `shift` / `steps` / `cfg` / `sampler` / `scheduler` / 推荐分辨率，同时保留用户当前提示词、所选项目与额外挂载 LoRA。
   - 参数防呆提示（`getMossParamWarnings`）：在 MOSS Base 下若 `shift < 4.3`、`steps < 30`、`cfg < 2.9` 或像素积 `> 2,200,000` 发出预警；在 MOSS SFT 下若 `shift > 4.3` 或 `< 2.5` 发出预警。
3. **MOSS 可视化坐标排版编辑器（`web/src/components/MossLayoutModal.jsx` + `web/src/mossLayout.js`）**：
   - 将多区域视觉构图（`character` / `object` / `text`）编译为 OpenMOSS 规范的单行 JSON Layout 字符串（`bbox_coord_space: "abs_centralized"`, `bbox_format: "yxyx"`）。
   - 支持画布对齐 16 倍数（`snap16`）、6 套单页/多格漫画内置排版预设、越界检测与跨分辨率等比缩放（`rescaleCompiledMossLayout`）、在负向提示词中自动剥离与渲染文字冲突的关键词（如 `text`、`speech bubbles`）。
4. **混合提示词批量解析器（`web/src/components/Pickers.jsx` `PromptParserModal` + `web/src/promptParser.js`）**：
   - 支持从长篇 Markdown 笔记或大模型输出中自动拆分多个分镜/关键帧代码块，提取正向提示词、负向提示词、尺寸、步数、CFG、Sampler/Scheduler、`shift` 与 LoRA 权重，支持逐条微调并批量提交队列。
5. **H3 视频关键帧网格与参数控制（`web/src/components/KeyframeGrid.jsx` + `web/src/h3Video.js`）**：
   - 支持最多 9 张参考图/关键帧拖拽或按键排序、可选手动帧号指定、路线 B 续写重叠帧选择（`5` 帧 / `22` 帧）、补帧选项（`off` / `48` / `60` fps）与 `video_crf`（`0..30`）。
6. **预设管理**：保存、加载和删除常用参数组合（`/api/presets`），提交后保留项目/LoRA 等上下文或从图库作品一键「复用参数」「局部重绘」「尾段续写」。

### 2.2 任务队列与实时监控（`web/src/pages/Tasks.jsx` + `backend/tasks.py`）

1. **持久化队列与恢复**：
   - 任务记录在 SQLite `records`（`kind='tasks'`）及 `tasks_index` 中。服务重启时，`Tasks.start()` 自动恢复 `queued` 任务、接管已下发但未完成的 `prompt_id` 避免重复生图，并将提交前中断的任务标记为可重试失败态。
2. **双端口并发调度（`8188 / 8189`）**：
   - 当 Colab 开启 `comfy_workers=2` 时，普通轻量出图任务可在双端口并行执行；任何 `media_kind == "video"` 或 `free_gpu_before_run == True`（如 SeedVR2 精修）的重任务会强制独占互斥执行。
3. **SSE 实时进度与计时统计**：
   - 通过 `/api/events` 推送采样步数（`sampling_step` / `total_steps`）、模型同步进度、分段耗时（`queue_seconds` / `prep_seconds` / `infer_seconds` / `upload_seconds`）与当次估算 CU 消耗，支持随时取消排队或运行中任务（向 ComfyUI 发 `/interrupt`）。
4. **分页与筛选**：支持按状态（`active` / `completed` / `failed` / `cancelled`）、媒体类型（`image` / `video`）与关键字分页检索（`tasks_index`）。

### 2.3 模型与工作流管理（`web/src/pages/Models.jsx` + `backend/workflows.py`）

1. **Drive 模型扫描与元信息编辑**：
   - `POST /api/models/scan` 扫描 Drive `DrawingStudio/models/<kind>/` 目录（支持 14 种标准目录：`checkpoints`、`loras`、`vae`、`embeddings`、`controlnet`、`upscale_models`、`diffusion_models`、`text_encoders`、`clip`、`clip_vision`、`seedvr2`、`latent_upscale_models`、`vfi_models`、`llm`），保留本地收藏、标签、家族（`family`）、触发词与备注。
2. **模型按需同步与断点续传**：
   - 同步通过 Colab Jupyter 控制通道在 GPU 内核侧直接向 Google Drive 下载，采用 `asyncio.Semaphore(2)` 限制并发数；写入 `.part` 临时文件并校验 MD5/字节数，取消时保留 `.part` 以备续传。
   - 在提交任务时，后端读取 ComfyUI `/object_info` 检查所有加载器声明的模型文件是否已在 GPU 就绪，仅同步缺失模型。
3. **自定义工作流导入与自动映射**：
   - 支持上传 ComfyUI **API Format JSON** 或 **LiteGraph UI Workflow JSON**（有就绪 GPU 时自动调用 `/object_info` 转换为 API 图）。
   - 支持动态 LoRA 槽位匹配（优先按 `node_id` 精确匹配，其次按文件名匹配；未命中槽位且已启用的 LoRA 自动串接追加到模型链尾部）。

### 2.4 图库、三层媒体与 Drive 项目文件夹（`web/src/pages/Gallery.jsx` + `backend/gallery.py`）

1. **Google Drive Scheme A 目录结构**：
   - `DrawingStudio/outputs/projects/<项目名>/`：存放按项目归档的原始媒体文件与同名 `<id>.json` 元数据旁车；
   - `DrawingStudio/outputs/originals/` 与 `upscaled/`：存放未分类作品及旁车。
   - 支持新建项目、重命名项目、删除项目（可选先迁移为未分类）、跨项目移动单张或批量作品，同步维护 Drive 远端文件夹。
   - 支持 `POST /api/gallery/sync` 扫描 Drive 文件夹，在不下载大体积原图的前提下补充或纠偏本地数据库索引。
2. **三层媒体访问与缓存策略**：
   - `/api/gallery/{id}/thumbnail`：`512×768` WebP（质量 85），本地常驻；
   - `/api/gallery/{id}/preview`：长边上限 `1600px` WebP（质量 88，保留 RGBA 透明通道；视频回落原视频流），缺失时从 Drive 自动回源生成并纳入 `512 MB`（`PREVIEW_CACHE_MAX_BYTES`）LRU 缓存；
   - `/api/gallery/{id}/download`：带 `Content-Disposition` 附件下载原始 `.png` / `.mp4` / `.webm`，缺失时回源并纳入 `256 MB`（`LOCAL_CACHE_MAX_BYTES`）异步 LRU 缓存；
   - `/api/gallery/{id}/media`：内联媒体流，支持 HTTP Range 分片播放视频；
   - 所有 4 个媒体端点统一返回 `Cache-Control: private, max-age=31536000, immutable`。
3. **本地自动瘦身**：`prune_local_after_archive` 默认开启（`true`），在 Drive 归档上传校验通过后清理本地大体积原图和本地 `.json` 旁车（保留缩略图与预览），也可随时通过 `POST /api/gallery/prune-local` 手动触发清理。
4. **批处理与视频后处理**：
   - 批量操作（`POST /api/gallery/batch`）：打包下载 ZIP（含原图/原视频与 `.json` 旁车）、批量改项目、批量打标、批量收藏、批量删除（同步移入 Drive 回收站）。
   - 抽取关键帧（`POST /api/gallery/{id}/extract-frame`）：抽取视频首帧或尾帧为 PNG 存入 `/api/uploads/` 供图生图/视频续写直接引用。
   - 多段视频拼接（`POST /api/gallery/concat`）：通过 `ffmpeg` 按序合并多个图库视频，支持 `trim_overlap_frames`（`0..240`，以 24fps 为时间基准自动折算重叠裁剪）和 `video_crf` 控制，自动继承首段视频的项目归属。

### 2.5 机器控制台与设置（`web/src/pages/Machine.jsx` + `web/src/pages/Settings.jsx`）

1. **Colab 生命周期状态机**：
   - 状态枚举：`off` → `allocating` → `bootstrapping` → `syncing` → `starting` → `starting_comfy` → `ready`，异常/结束态包括 `stopping`、`disconnected`、`allocation_unknown`、`error`。
   - `start()` 前通过 `reserve_start()` 原子占位防止并发重复申请 GPU；若开机或释放遇到模棱两可的网络异常，切入 `allocation_unknown` 并保留句柄等待人工核对/重置，不盲目重开第二个实例。
2. **安全设置与独立 OAuth2 授权管理（`backend/oauth_flow.py` + `web/src/components/OAuthPanel.jsx`）**：
   - 管理员密码使用随机 16 字节盐 + 异步 `hashlib.scrypt(n=16384, r=8, p=1)` 存储与校验；登录颁发 30 天有效 `drawing_session` HttpOnly Strict Cookie，并在 SQLite `records(kind='sessions')` 持久化保存，失败限流返回带 `Retry-After` 的 HTTP `429`。
   - 内置独立的 Google Colab 与 Google Drive 授权向导，支持三种绑定方式：**PKCE 手动复制授权码/回调 URL**、**同源 HTTPS 弹窗回调**（`/api/oauth/{purpose}/callback`，由一次性高熵 `state` 令牌防护 CSRF）、**直接导入已有 JSON 凭据并联网验活**，以及 **测试连通性** 与 **解绑清理**。
   - 凭据通过 `private_json` 严格以 `0600` 权限落盘至 `colab.json` / `drive.json`；`GET /api/settings` 与 `/api/oauth/*` 自动脱敏所有 `*token*`、`*secret*`、`*credential*`、`password_hash` 字段，仅返回掩码后 `client_id_preview` 与 `account_email`。GCP Testing 模式下签发的 `refresh_token` 默认约 7 天过期，可在界面一键「重新授权」续期，说明见 [docs/OAUTH_SETUP.md](./docs/OAUTH_SETUP.md)。
   - 支持创建/查看前缀/随时吊销 `ds-...` 格式 API Key；`/v1/*` 请求记录耗时、状态码和 Key ID（`GET /api/requests`）。

---

## 3. 代码结构导航

| 路径 | 职责说明 |
| :--- | :--- |
| [backend/main.py](./backend/main.py) | FastAPI 应用入口、生命周期管理（`lifespan`）、中间件鉴权、全部 `/api/*` 与 `/v1/*` 路由、`/comfy/*` HTTP/WS 代理、SSE `/api/events`、空闲自动关机看门狗 `idle_watchdog` |
| [backend/auth.py](./backend/auth.py) | `Auth`：异步 `scrypt` 密码校验、SQLite 持久化 30 天 Session Cookie、IP 登录限流（`429 Retry-After`）与可吊销 `ds-...` API Key |
| [backend/oauth_flow.py](./backend/oauth_flow.py) | `OAuthFlowManager`：Google Colab / Drive 独立 OAuth2 PKCE、同源回调、凭据导入验活与连通性测试 |
| [backend/database.py](./backend/database.py) | `Database`：SQLite WAL 封装、主表 `records(kind, id, payload)`、二级索引 `gallery_index` 与 `tasks_index`、轻量摘要构造 |
| [backend/runtime.py](./backend/runtime.py) | `OAuth` 与 `Runtime`：Colab OAuth 自动刷新、隧道交互（`/tun/m/*`）、Jupyter Kernel WebSocket 命令执行、断连检测、CU 计费与显存探测 |
| [backend/comfy.py](./backend/comfy.py) | `Comfy`：在 Colab 内核侧执行 ComfyUI HTTP/WS 代理请求、多端口健康探测、Drive 模型分块断点下载到 Colab 磁盘 |
| [backend/drive.py](./backend/drive.py) | `Drive`：Google Drive API v3 客户端、文件夹缓存与项目目录管理、分块上传（含 Resumable 会话）、`'llm'` 分类扫描与下载校验 |
| [backend/model_catalog.py](./backend/model_catalog.py) | 公开模型目录、`MODEL_PACKS`（含 SeedVR2/RIFE/Qwen4/Essay Humanizer）、工作流缺模映射与 URL 解析 |
| [backend/model_downloader.py](./backend/model_downloader.py) | `DriveModelDownloader`：`server` 零本地落盘流式直传与 `colab` 机房高速中转下载至 Drive（含 SHA-256 校验与 SSRF 防护） |
| [backend/llm_runtime.py](./backend/llm_runtime.py) & [colab/llm_bootstrap.py](./colab/llm_bootstrap.py) | `LlmRuntime` 与 GPU 启动器：支持 `llama_cpp` / `ninfer` 双引擎、Qwen4 L4 256K / G4 512K、Essay Humanizer v2.0、Drive 缓存优先与可选 `frpc` 隧道 |
| [backend/workflows.py](./backend/workflows.py) | `WorkflowStore`：8 个内置工作流生成（`_builtin`）、UI→API 图转换（`ui_to_api`）、参数映射、H3 控制与 `17k+5` 帧对齐、SeedVR2 参数校验、LoRA 槽位精确更新与尾链动态追加 |
| [backend/tasks.py](./backend/tasks.py) | `Tasks`：持久化任务队列、双端口并发与重任务互斥调度、输入素材上传、ComfyUI 轮询与结果收集归档 |
| [backend/gallery.py](./backend/gallery.py) | `Gallery`：图库归档、WebP 缩略图与高清预览生成、Drive 同步与项目迁移、256MB/512MB LRU 缓存修剪、`ffmpeg` 抽帧与视频拼接 |
| [colab/bootstrap.py](./colab/bootstrap.py) | 注入 Colab GPU 执行的启动脚本：克隆/更新 ComfyUI、安装白名单 GitHub 自定义节点、链接 RIFE 权重、按指定 `workers`（1 或 2）启动 ComfyUI 进程 |
| [web/src/App.jsx](./web/src/App.jsx) | 应用壳层、登录态、导航（绘图/任务/模型/图库 + 机器/设置弹窗）、SSE 事件总线分发与草稿持久化 |
| [web/src/pages/Draw.jsx](./web/src/pages/Draw.jsx) | 绘图/视频/精修主表单、MOSS Base/SFT 切换、H3 路线切换、参数预警与批量提交 |
| [web/src/pages/Tasks.jsx](./web/src/pages/Tasks.jsx) | 任务列表、实时状态、任务详情快照、耗时/CU 拆解、取消与一键复用 |
| [web/src/pages/Models.jsx](./web/src/pages/Models.jsx) | 模型检索、家族/状态筛选、GPU 同步/批量同步/取消/清缓存、工作流管理与编辑器 |
| [web/src/pages/Gallery.jsx](./web/src/pages/Gallery.jsx) | 项目文件夹侧栏/筛选、分页图库、详情弹窗（缩略图→高清预览→全屏原图）、批量操作、导入与视频拼接弹窗 |
| [web/src/pages/Machine.jsx](./web/src/pages/Machine.jsx) | GPU 选择与开机/关机/重启/重置控制、CU 配额与显存进度、未授权快捷跳转与运行时日志 |
| [web/src/pages/Settings.jsx](./web/src/pages/Settings.jsx) | 主题切换、内嵌 Colab/Drive OAuth 授权面板、Drive 根目录与自动瘦身、并发数、API Key 与密码修改 |
| [web/src/components/OAuthPanel.jsx](./web/src/components/OAuthPanel.jsx) | Google Colab & Drive 独立授权向导面板（PKCE 手动授权 / Web 回调 / JSON 导入 / 连通性测试 / 解绑） |
| [web/src/oauthHelpers.js](./web/src/oauthHelpers.js) | GCP `client_secret*.json` 与已有凭据 JSON 解析校验辅助 |
| [web/src/machineState.js](./web/src/machineState.js) | 运行时状态判定与前端展示语义映射（`v1.0.42` 新增） |
| [web/src/mossLayout.js](./web/src/mossLayout.js) | MOSS 坐标排版预设、16 倍数吸附、编译/反编译、缩放与冲突负向词清理 |
| [web/src/promptParser.js](./web/src/promptParser.js) | 混排文档多提示词批量解析器（支持 Markdown/代码围栏/参数表与防笔记污染） |
| [web/src/promptBatchParams.js](./web/src/promptBatchParams.js) | 批量参数合并、MOSS Base/SFT 检测与参数警报规则 |
| [web/src/h3Video.js](./web/src/h3Video.js) | H3 视频模式识别、分辨率与帧率选项及提交载荷构建 |
| [web/src/taskData.js](./web/src/taskData.js) | 任务类型识别、工作流分类徽章、规格摘要、耗时与 CU 格式化 |
| [ops/import_workflows.py](./ops/import_workflows.py) | 无第三方依赖的公开工作流批量导入脚本（支持 `--dry-run`） |
| [ops/download_models.py](./ops/download_models.py) & [ops/deploy_llm.py](./ops/deploy_llm.py) | 无第三方依赖的终端 CLI：批量下载模型到 Drive（支持工作流缺模/Pack/HF-Mirror）、一键部署 LLM 并校验 `/v1/chat/completions` |
| [ops/register_h3_ab.py](./ops/register_h3_ab.py) | 专项注册 H3 工作流并核对缺失 FL2VA 模型的脚本 |
| [ops/install_frame_interpolation.py](./ops/install_frame_interpolation.py) | 在就绪 GPU 上在线安装 `ComfyUI-Frame-Interpolation` 并重启 ComfyUI |
| [ops/h3_gpu_control.py](./ops/h3_gpu_control.py) | 容器内通过 stdin 向运行中 Colab GPU 内核发送受控诊断代码 |
| [ops/backup.sh](./ops/backup.sh) | 使用 SQLite Online Backup API 安全备份数据库、配置与工作流 |
| [ops/install-termux.sh](./ops/install-termux.sh) & [ops/termux-oneclick.sh](./ops/termux-oneclick.sh) | Android Termux 纯 Python 环境安装器、一行命令全自动部署启动脚本、唤醒锁与桌面 Widget 脚本 |
| [android/](./android/README.md) | 一体化全栈 Android APK 工程（`com.tizenry.drawingstudio`，Chaquopy Python 3.12 + FastAPI + React + 前台保活服务 + 原生下载/OAuth 桥） |
| [.github/workflows/ci.yml](./.github/workflows/ci.yml) | GitHub Actions 自动化 CI 门禁：后端 Python 3.12 全量单测、前端 Node 20 单测与 Vite 构建、Docker Compose 与 Dockerfile 校验 |

---

## 4. API 端点与数据结构摘要

### 4.1 公开与鉴权路由

- **公开路由**：`GET /api/health`、`GET /api/auth/status`、`POST /api/auth/login`；以及由一次性高熵 `state` 令牌防护的 Google OAuth 回调端点 `GET /api/oauth/colab/callback`、`GET /api/oauth/drive/callback`。
- **其余全部路由**（`/api/*`、`/v1/*`、`/comfy/*`、WS `/comfy/ws`）必须携带有效 `drawing_session` Cookie 或 `Authorization: Bearer ds-...`。

### 4.2 核心 API 分组

| 分组 | 端点 |
| :--- | :--- |
| 鉴权与设置 | `POST /api/auth/logout`、`GET/PATCH /api/settings`、`GET/POST /api/keys`、`DELETE /api/keys/{key_id}`、`GET /api/requests`、`GET /api/events` |
| OAuth 独立授权 | `GET /api/oauth/status`、`GET/POST /api/oauth/colab/accounts`、`DELETE /api/oauth/colab/accounts/{account_id}`、`POST /api/oauth/colab/active`、`POST /api/oauth/{purpose}/start`、`POST /api/oauth/{purpose}/exchange`、`GET /api/oauth/{purpose}/callback`、`POST /api/oauth/{purpose}/import`、`POST /api/oauth/{purpose}/test`、`DELETE /api/oauth/{purpose}` |
| 运行时 | `GET /api/runtime`、`GET /api/runtime/gpus`、`GET /api/runtime/logs`、`POST /api/runtime/start`、`POST /api/runtime/stop`、`POST /api/runtime/reset`、`POST /api/runtime/recover`、`POST /api/runtime/restart` |
| LLM Studio | `GET /api/llm`、`GET /api/llm/deploy-script`、`POST /api/llm/start`、`POST /api/llm/stop`、`POST /api/llm/reset`、`POST /api/llm/recover`、`POST /api/llm/chat`、`GET /api/llm/v1/models/{model_id}`、`ANY /api/llm/v1/*` |
| 模型与工作流 | `GET /api/models`、`GET /api/models/catalog`、`GET /api/models/workflow-missing/{workflow_id}`、`GET/POST /api/models/downloads`、`POST /api/models/downloads/{task_id}/{cancel,retry}`、`POST /api/models/scan`、`PATCH/DELETE /api/models/{model_id}`、`POST /api/models/{model_id}/sync`、`POST /api/models/sync-batch`、`POST /api/models/{model_id}/sync/cancel`、`DELETE /api/models/{model_id}/cache`、`GET/POST /api/workflows`、`GET/DELETE /api/workflows/{workflow_id}`、`GET/POST/DELETE /api/presets` |
| 任务与上传 | `GET/POST /api/tasks`、`GET /api/tasks/{task_id}`、`POST /api/tasks/{task_id}/cancel`、`POST/GET /api/uploads` |
| 图库与媒体 | `GET /api/gallery`、`GET/POST /api/gallery/projects`、`PATCH/DELETE /api/gallery/projects/{project_name}`、`POST /api/gallery/sync`、`POST /api/gallery/prune-local`、`POST /api/gallery/import`、`POST /api/gallery/batch`、`POST /api/gallery/concat`、`GET/PATCH/DELETE /api/gallery/{id}`、`GET /api/gallery/{id}/thumbnail`、`GET /api/gallery/{id}/preview`、`GET /api/gallery/{id}/download`、`GET /api/gallery/{id}/media`、`POST /api/gallery/{id}/extract-frame`、`POST /api/gallery/{id}/archive` |
| OpenAI & ComfyUI | `GET /v1/models`、`GET /v1/models/{model_id}`、`POST /v1/chat/completions`、`POST /v1/completions`、`POST /v1/embeddings`、`POST /v1/responses`、`POST /v1/responses/input_tokens`、`POST /v1/images/generations`、`POST /v1/images/edits`、`ANY /comfy/{path}`、`WS /comfy/ws` |

### 4.3 SQLite 存储结构（`data/studio.sqlite3`）

- **`records(kind, id, payload)`**：核心 JSON 文档表，存放 `settings`、`sessions`、`keys`、`models`、`presets`、`projects`、`tasks`、`gallery`、`requests`。
- **`gallery_index`**：由 `Database` 自动维护与回填的图库检索索引，剥离庞大的 `api_workflow` / `model_snapshot`，加速按 `project`、`media_type`、`favorite`、`model`、`lora`、`tag`、`date`、`q` 的分页查询。
- **`tasks_index`**：任务检索与状态计数索引，支持快速分页与活动任务统计。
- **工作流存储**：自定义与导入工作流以独立 `.json` 文件持久化在 `data/workflows/<id>.json`。

---

## 5. 参数硬约束速查

1. **MiniMax H3 视频**：
   - `width`、`height` 须为 **`32` 的正整数倍**（`32..16384`）。
   - 采样 `fps` 固定 **`24`**；`length`（`5..3600`）与 `duration_seconds` 自动向上对齐至 **`5 + 17k`**。
   - `continue_frames`（路线 B 尾段续写）须满足 `17k + 5` 且严格小于本段总 `length`。
   - `ref_images` / `keyframes` 最多 **9 张**。
2. **SeedVR2 视频精修（`video-seedvr2`）**：
   - `resolution` 为 `128..4096` 偶数（默认 `1080`）；`max_resolution` 为 `0` 或 `128..8192` 偶数。
   - `frame_batch_size` 须满足 **`4k + 1`**（`1..65`，默认 `5`）；`temporal_overlap`（`0..16`）须严格小于 `frame_batch_size`。
   - `color_correction` 允许值：`lab`、`wavelet`、`wavelet_adaptive`、`hsv`、`adain`、`none`。
3. **MOSS 排版与流调度**：
   - 坐标排版画布宽高推荐为 **`16` 的正整数倍**；`shift` 范围 `0..100`（MOSS Base 默认 `5.0`，MOSS SFT 默认 `3.5`）。
4. **项目名称校验**：
   - 长度 `<= 80` 字符，不允许包含 `/`、`\`、控制字符（`< 32`）以及保留值 `__none__`、`.`、`..`。

---

## 6. 公开版脱敏与清理记录

为确保代码仓库可安全分发与后续开源，本次整理已完成以下清理：

1. **彻底剔除两个自制私有 LoRA 及专属工作流**：
   - 剔除原私人画风 LoRA（古风绘本风格 LoRA 系列）及其 5 个绑定工作流（原 MOSS Base/SFT、Krea2+MOSS 双采、Anima/Illustrious SeedVR2 打包工作流），并替换为可直接基于公开底模运行的 5 个工作流：`moss-base.json`、`moss-sft.json`、`krea2-moss-dual.json`、`pack-anima-seedvr2.json`、`pack-illustrious-seedvr2.json`。
   - 确保不含自制游戏立绘 CG LoRA 及对应特调工作流；保留 `hsr-style-3066017.json` 中来自 Civitai 的公开模型 `anima_hsr_cg.safetensors`（Civitai 2727585）。
   - 同步清理前端预设/排版/徽章及前后端测试夹具中的私有 LoRA 名称、触发词与个人角色示例。
2. **移除历史私有运维/快照文件**：
   - 删除 `Dockerfile.1.0.27-layer`、`SOURCE.md`、`ops/ROLLBACK-README.md`、`ops/register.py`、`ops/drive_import.py`。
   - 参数化 `ops/backup.sh` 与 `ops/register_h3_ab.py`，去除内部目录与私人 Google Drive 文件 ID 硬编码，新增标准化的 `ops/import_workflows.py`。
3. **凭据隔离**：
   - 源码树完全不含任何生产数据库、`data/`、`config/private/*.json`、`.env`、管理员密码或 API Key。

---

## 7. 运维、备份、升级与回滚指引

### 7.1 数据备份（含 SQLite WAL 铁律）

权威持久化状态位于宿主机的：
- `./data/studio.sqlite3`（以及 WAL/SHM 文件）
- `./data/workflows/`、`./data/admin-password`、`./data/runtime.json`
- `./config/private/colab.json`、`./config/private/drive.json`

**切勿直接热拷贝运行中的 `.sqlite3` 单文件而忽略 `-wal`！** 请始终使用内置在线备份脚本或先停容器后再完整复制：

```bash
STUDIO_DIR=/opt/drawing-studio bash ops/backup.sh
```

### 7.2 升级与回滚检查清单

1. **升级前检查**：
   - 查询 `GET /api/tasks?status=running` 与 `GET /api/tasks?status=queued` 确认无活跃或排队中的推理任务。
   - 查询 `GET /api/runtime` 确认无正在进行的模型同步；升级控制面容器本身不会销毁已启动的 Colab GPU，但尽量避免在模型传输中重启。
2. **执行构建与更新**：
   - 先运行 `ops/backup.sh` 完成在线备份。
   - 执行 `docker compose build && docker compose up -d`。
3. **上线后验收**：
   - 验证 `GET /api/health` 返回 `{"ok": true, "version": "1.1.2"}`。
   - 验证登录态、`/api/runtime` 状态接管、`GET /api/gallery?page=1&limit=12` 列表及视频播放（206 Range）。
4. **回滚方法**：
   - 若需回滚，先在无活跃任务时停止容器，切回旧镜像版本并恢复升级前备份的 `data/` 与 `compose.yaml`，再启动容器。
