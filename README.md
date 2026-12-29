# LinkHub · 链接解析与下载任务管理系统

> 单机部署的链接解析与下载任务管理 Web 应用：粘贴文本自动提取 B站 / 夸克 / 磁力链接（或上传 `.torrent`）→ 解析确认 → 调度下载 → 任务中心 / 文件库 / 仪表盘 / 日志 / 设置 / 用户管理 一体化。
>
> 后端 Python FastAPI + SQLite，前端 Vue 3 + Vite + ECharts，单机运行、一条命令启动、不依赖外部云服务。

---

## 1. 环境要求

| 组件 | 要求 | 本机实测版本 |
|---|---|---|
| Python | 3.11+（含 venv） | 3.13.14 |
| Node.js / npm | Node 18+（仅构建前端时需要；仓库已附带 `frontend/dist` 构建产物） | v22.23.4 / 10.9.9 |
| aria2 | 1.37+（BT 下载依赖，`bin/aria2c.exe`，仅监听 127.0.0.1） | 1.37.0 |
| ffmpeg | 7+（B站高清合并 / 仅音频转 MP3 依赖，`bin/ffmpeg.exe`） | 9.1-essentials_build |
| yt-dlp | 随 `backend/requirements.txt` 安装（B站解析与下载） | 2026.12.12 |
| 浏览器 | Chrome / Edge（Playwright UI 测试使用系统 Chrome） | Chrome 158 |

关键 Python 依赖（`backend/requirements.txt`，实际安装版本）：fastapi 0.169.1、uvicorn 0.58.0、SQLAlchemy 2.1.10、pydantic 2.14.4、passlib 1.9.6 + bcrypt 5.1.0、cryptography 51.0.1、httpx 0.29.0、openpyxl 3.1.5、python-multipart 0.0.37、yt-dlp 2026.12.12；测试另需 playwright 1.66.1。

**外部依赖安装指引**

- **aria2**：Windows 将 `aria2c.exe` 放入项目 `bin/` 目录（已内置），或安装后加入 PATH。Linux：执行 `sudo apt install aria2`；若系统源不可用，程序启动时会自动从 Debian 镜像下载 aria2 与 libaria2 的 deb 解包到 `数据目录/bin/aria2/` 并补齐缺失动态库（如 `libssh2.so.1`），无需手动干预（云端实测可用，见 `docs/VERIFICATION.md` §8.12）。程序启动时自动以 `--enable-rpc --rpc-listen-port=6800 --rpc-listen-all=false --rpc-secret=linkhub-local-secret` 拉起 aria2c 并仅监听 `127.0.0.1`；若未找到可运行的 aria2c，BT 解析/下载会返回明确的错误信息（不崩溃）。
- **ffmpeg**：Windows 将 `ffmpeg.exe`、`ffprobe.exe` 放入 `bin/`（已内置），或安装后加入 PATH。缺失时「仅音频转 MP3」「1080P 合并」受限，界面「解析下载」页会显示环境检测徽标 `ffmpeg`。
- **yt-dlp**：已写入 requirements，`start.bat` 会自动安装/复用 `.venv\Scripts\yt-dlp.exe`。

---

## 2. 启动方式（一条命令）

**Windows**：双击或命令行执行

```bat
start.bat
```

**Linux / macOS / Git Bash**：

```bash
./start.sh
```

脚本执行流程：创建/复用 `.venv` → 检查并安装后端依赖 → 若 `frontend/dist/index.html` 不存在则 `npm install && npm run build` → 检查 yt-dlp / aria2c / ffmpeg → 启动 `uvicorn app.main:app --host 127.0.0.1 --port 8000 --app-dir backend`（`start.bat` 延迟 3 秒自动打开浏览器）。

**访问地址**：<http://127.0.0.1:8000>（默认仅监听本机 127.0.0.1；如需局域网访问请自行将 `--host` 改为 `0.0.0.0` 并评估风险）

**手工启动（等价命令）**：

```bash
.venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --app-dir backend
```

**重置为干净种子数据**（会清空数据库；示例文件库记录为演示数据，磁盘上不存在对应文件）：

```bash
rm -f data/linkhub.db
PYTHONPATH=backend .venv/Scripts/python.exe -m app.db
```

> 说明：`data/.secret_key` 为 Cookie 加密密钥（Fernet），首次启动自动生成，请勿提交/泄露；`data/linkhub.db` 为 SQLite 数据文件；`downloads/` 为下载根目录（可在设置页修改）。
>
> 交付状态：仓库内 `data/linkhub.db` 保留本机真实任务数据（8 条任务 / 3 条文件库记录，均不含测试残留）；执行 `start.bat` / `start.sh` 后服务会自动拉起 aria2c（127.0.0.1:6800）并在 127.0.0.1:8000 提供页面；后台调度线程会按「保留天数」每小时自动巡检清理一次过期记录。

---

## 3. 测试账号

| 用户名 | 密码 | 角色 | 说明 |
|---|---|---|---|
| `admin007` | `Wn3%Yb6^Th1*Jf5(Qs0)` | 超级管理员（super_admin） | 首次初始化自动创建，密码仅以 bcrypt 哈希存储 |
| `demo` | `Demo@12345` | 普通用户（user） | 种子演示用户，用于演示数据隔离 |

> 种子数据：4 个示例任务（T-seed-0001 completed / T-seed-0002 failed / T-seed-0003 completed / T-seed-0004 cancelled）、2 条示例文件库记录（`示例视频.mp4`、`示例文档.pdf`，仅演示用的元数据，磁盘无实体文件，故文件库 `exists=false`）、6 条操作日志、3 条登录日志、2 条通知、2 条解析记录。

---

## 4. 功能清单

### 4.1 账号与权限
- 登录 / **自助注册** / 退出 / 修改密码 / 登录态校验（`GET /api/auth/me`）；服务端会话 Token（`Authorization: Bearer <token>`，24 小时过期）。
- **注册**（登录页「注册账号」页签，`POST /api/auth/register`）：用户名仅限字母、数字、下划线（2–64 位）；密码 8–64 位、不能含空白、需同时包含字母和数字；昵称可选（≤64）；用户名重复返回 400「用户名已存在」；前端实时校验提示；注册成功自动登录（角色 `user`）并写登录日志与操作日志（`module=auth action=register`）。
- 角色：`super_admin`、`user`；接口级权限校验（`require_admin` / 任务与文件归属校验）。
- **数据隔离**：普通用户只能看到并操作**自己**的任务、文件库文件、解析记录、操作日志、登录日志、导出数据、站内通知与 SSE 事件；管理员（`super_admin`）可见全部。越权访问他人任务 / 文件返回 403，用户管理仅超管可用。日志页对普通用户显示「仅显示本人的日志」提示。
- 不能禁用/删除自己；不能降级最后一个超管；至少保留一个可用超管。
- 用户管理（仅超管）：新增、编辑昵称/角色/禁用启用、重置密码、搜索、分页。

> 管理员与普通用户均可访问 `/logs`（管理员看全部，普通用户看本人）；只有 `/users` 仍为超管专属。

### 4.2 解析操作窗口（`/parse`）
- 大输入框粘贴多条文本 → 自动提取并分类：B站（`bilibili.com`、`b23.tv`、`m.bilibili.com`）、夸克（`pan.quark.cn`）、磁力（`magnet:?xt=urn:btih:...`，32/40 位 hex）。
- 上传 `.torrent`（仅限 `.torrent` 后缀、bencode 校验、≤ 20MB）。
- 不支持的链接明确提示「不支持的链接类型」并展示原因，不进入任务队列。
- 卡片展示：
  - B站：标题 / 封面 / 时长 / 清晰度（1080P/720P/480P/360P，标注是否需大会员）/「仅音频」勾选；
  - 夸克：递归展开文件夹后的文件列表勾选（显示文件相对路径与总大小；Cookie 登录态有效性提示）；
  - BT：文件列表勾选 / 总大小 / 元数据获取中可取消。
- 确认后创建任务；同一链接已有进行中任务时提示防重复（普通用户仅与本人任务比对，互不影响）。
- **解析历史与最近链接**：`GET /api/parse/history` 返回本人最近 20 条解析记录与最近 30 个解析过的链接；页面展示「最近解析过的链接」快捷标签（点击即重新提取）与可展开的解析历史列表（支持「复用」）。
- **从剪贴板识别**：点击「📋 从剪贴板识别」读取剪贴板文本并自动提取链接；浏览器不支持或拒绝授权时降级提示手动粘贴（Ctrl+V）。
- **输入提示与友好错误**：空输入 / 超过 19000 字符即时提示；解析、解析卡片加载、创建任务、种子文件上传的错误统一经 `friendlyError()` 转换为人能看懂的原因（如「分享链接已失效」「B站 Cookie 已失效或未登录」「网络连接失败」），并保留「（原始信息：…）」便于排查。

### 4.3 三类适配器
- **B站**（yt-dlp，参数数组调用 subprocess）：b23.tv 短链跳转、清晰度选择、仅音频（m4a→ffmpeg 转 MP3）、字幕语言可选、Cookie 在设置页配置（加密存储、脱敏展示）。不绕过 DRM / 大会员 / 付费内容。
- **夸克**：分享链接解析（匿名即可列出元数据；根目录为文件夹时自动递归展开，深度上限 6 层、单目录 20 页、总计 1000 个文件）与**真实下载**（需登录态 Cookie，见下）；Cookie Fernet 加密存储、界面与日志脱敏；Cookie 失效 / 分享不存在 / 接口变化 / 空间不足返回明确错误码（`auth_required` / `invalid` / `api_changed` / `quota` / `network`），**不伪造成功**；解析结果附带 `cookie_logged_in` 提示当前保存的 Cookie 是否仍为登录态。
  - **真实下载流程**（2026-12-29 实测可用）：校验登录态（`member` 接口）→ 网盘剩余容量预检 → 在网盘根目录创建独立临时目录 `LinkHub临时转存-<随机后缀>` → 将所选文件逐个转存进临时目录（`share/sharepage/save` 后轮询 `task`，实测根目录与嵌套文件夹内文件均成功）→ `file/download` 取直链（校验直链必须为 `*.quark.cn` 域名，防止 Cookie 外泄）→ 带 Cookie 流式下载到本地 `.part` 临时文件、校验字节数后原子替换为最终文件 → 无论成功/失败/取消均在收尾清理本地 `.part` 与网盘临时目录（任务 `options.quark_temp_fid` 持久化，取消/失败/重启后可兜底清理）。
  - 说明：转存期间会**临时占用用户网盘空间**（下载完成即释放）；空间不足时任务明确失败并提示所需/剩余空间。暂停/取消会中止流式下载并清理未完成文件，继续会重新下载（不续传）。夸克删除的文件可能进入其回收站（未验证）。
- **BT**（优先本机 aria2 JSON-RPC，仅监听 127.0.0.1；qBittorrent 未实现）：磁链两阶段元数据（`bt-metadata-only` 保存 `.torrent` → 读取文件列表并清理探测任务）、可选文件、暂停/继续/取消/重试、完成后停止做种（`--seed-time=0`）、启动依赖检查与安装指引。

### 4.4 下载任务中心（`/tasks`）
- 字段：任务号、类型、标题、文件名、总大小、已下载、进度、速度、状态、错误信息、创建人、创建时间、完成时间、原始链接。
- 状态机：`待解析 → 解析中 → 待确认 → 排队 → 下载中 → 已暂停/已完成/失败/已取消`，非法流转返回 400（如对已完成任务 pause/resume/retry）。
- 操作：暂停 / 继续 / 取消 / 重试 / 删除；取消后清理未完成临时文件（B站：tracked 产物与 `.part/.ytdl/.temp`；BT：aria2 任务文件及目录内对应文件；夸克：本地 tracked 文件与 `.part`，并清理网盘临时转存目录）；删除任务同步删除其每文件进度记录（`task_files`），文件库产物保留。
- **任务详情增强**：
  - 实时速度、**预计剩余时间（ETA）**（下载中且速度 > 0 时按 `(total - done) / speed` 计算，`eta_seconds` 字段）；
  - **队列位置**（`queued` 状态返回 `queue_position` / `queue_total`，页面显示「第 x 位 / 共 y 个排队任务」）；
  - **每文件进度**（`task_files` 表持久化：文件名、大小、已完成字节、状态 `pending/downloading/completed/skipped`、百分比进度条）；
  - **失败原因可复制**：详情弹窗将错误转为可读原因并提供「📋 复制」按钮，下方保留原始错误信息；
  - **单任务重试**：`failed` / `cancelled` 状态详情底部提供「重试任务」按钮。
- 重启恢复：重启前「下载中」任务在服务重启后自动接管（aria2 按 gid / infoHash 接管续传；yt-dlp 任务重新排队），
- 并发：最大并发数可配（默认 2，范围 1–10），FIFO 公平调度；同一任务不会重复执行（每任务独立执行实例令牌 `run_id`，暂停/取消立即使旧监控线程失效并释放并发名额）。
- 实时更新：SSE `/api/tasks/sse/events` + 5 秒轮询兜底。
- 安全：下载目录固定（设置页可配置，校验目录存在），`resolve_safe_path` 防路径穿越，`sanitize_filename` 清理文件名，重名自动加序号；磁盘不足 / 失败给明确原因并写入站内通知。
- 文件库（`/files`）：
  - 列出已完成登记文件，支持下载（权限校验：普通用户仅本人文件）与删除；点击列表右侧「复制路径」复制完整磁盘路径；
  - **图片 / 音视频预览**：图片、视频、音频类文件提供「预览」按钮（`GET /api/files/{id}/preview` 以 `inline` 方式返回，页面弹窗内 `<img>` / `<video controls>` / `<audio controls>` 播放）；
  - **批量删除**：行首复选框 + 表头全选，选中后显示「批量删除（N）」，页面内确认框二次确认，`POST /api/files/batch-delete` 逐条返回 `deleted / skipped / failed`，失败项在 toast 中提示原因；
  - **按类型 / 大小筛选**：类型（图片 / 视频 / 音频 / 压缩包 / 文档 / 其他，按扩展名判定 `kind`）、大小预设（<10MB、10–100MB、100MB–1GB、>1GB）与自定义区间（`min_size` / `max_size`）；
  - **存储占用统计**：`stats` 按当前用户可见范围汇总文件总数、总占用、按类型分布、按来源分布（筛选不改变统计口径，`usage` 反映当前筛选结果）。

### 4.5 仪表盘（`/dashboard`）
- 统计卡片：任务总数 / 下载中 / 已完成 / 失败 / 存储占用；近 7 天趋势、来源占比、成功率环形图（ECharts）；最近任务 / 解析 / 操作列表；空数据与分母为 0 时显示「暂无数据」。

### 4.6 数据导出
- 任务 / 解析记录 / 操作日志 / 登录日志 均支持 `.xlsx` 与 `.csv` 导出：`/api/export/{tasks,parses,ops,login_logs}`。
- 导出严格匹配当前列表筛选（状态/类型/关键字/时间范围等）、不含已删除任务；导出按钮 loading 防重复；导出写操作日志（谁 / 何时 / 导出对象 / 筛选条件 / 条数）。
- 页面入口：任务中心（任务导出）、日志页（操作日志 / 登录日志 / 解析记录 三个页签各自导出）。

### 4.7 日志（`/logs`，超管看全部；普通用户仅本人日志）
- 操作日志：时间 / 操作人 / IP / UA / 模块 / 动作 / 对象 / 结果 / 变更摘要；覆盖登录登出、注册、解析、任务操作、设置变更、Cookie 修改（脱敏）、用户管理、角色变更、导出、清理等。
- 登录日志：时间 / 用户名 / 结果 / IP / UA / 消息（成功与失败均记录）；普通用户仅能看到本人用户名的登录日志。
- 只增不删：后端仅提供只读查询接口，无修改/删除接口；支持筛选、分页、详情弹窗、导出（导出同样按用户隔离）。
- 解析记录（只读列表）：时间 / 记录 ID / 类型 / 发现-有效-未知链接数 / 原始输入 / 创建人，支持类型、关键字、时间筛选与导出；普通用户仅看到与导出本人的解析记录。

### 4.8 设置与通知
- 设置（`/settings`）：
  - 全局设置（下载根目录、最大并发 1–10、每任务限速 KB/s、保留天数 1–3650）**仅超管可修改**，普通用户修改返回 403「仅超级管理员可修改全局设置；普通用户可保存个人 Cookie」；
  - **个人信息与 Cookie**：任何登录用户均可保存、清除**自己的** B站 / 夸克 Cookie（按 `bili:{user_id}` / `quark:{user_id}` 独立 Fernet 加密存储，界面脱敏展示），任务解析与下载使用**任务创建者本人**的 Cookie；卡片内附「如何获取 Cookie」可折叠简易教程；改设置记操作日志（Cookie 修改脱敏）；
  - **保留天数自动清理**：后台调度线程每小时（`LINKHUB_AUTO_PURGE_SEC`，默认 3600 秒；启动后延迟 `LINKHUB_AUTO_PURGE_GRACE_SEC`，默认 8 秒先巡检一次）自动按 `retention_days` 清理过期终态任务（已完成 / 失败 / 已取消且创建时间早于阈值），同时删除其文件库记录与磁盘文件、清理夸克任务遗留的网盘临时转存目录、超过 24 小时的 `.part/.ytdl/.temp` 临时文件、陈旧 `.torrent` 元数据缓存、陈旧解析记录与过期会话；确有清理时写操作日志（`action=auto_purge_expired`）并通知超管（「自动清理完成」）。设置页保留「清理过期任务记录」按钮可立即手动触发（`POST /api/tasks/purge-expired`，仅超管）。
- 站内通知：任务完成 / 失败 / 磁盘空间不足提醒 / 自动清理完成通知，支持标记已读；普通用户仅能看到本人通知。
- 个人中心（`/profile`）：修改昵称、修改密码。

### 4.9 界面与交互
- 侧边导航（仪表盘 / 解析下载 / 任务中心 / 文件库 / 日志 / 设置 / 用户管理）+ 顶栏（通知、用户菜单、主题切换）+ 内容区；普通用户导航不含「用户管理」，用户菜单显示「设置 / Cookie」，管理员显示「系统设置」。
- 浅色/深色主题切换并记住（localStorage）；响应式（窄屏侧边栏折叠 + 汉堡菜单）；导航高亮与面包屑。
- 表格、表单、弹窗均含 loading / 空状态 / 错误态 / 自定义确认框；toast 提示，不使用原生 `alert` / `confirm`；按钮禁用态与必填校验。

### 4.10 数据与安全
- SQLite 持久化 + 种子脚本（`python -m app.db`）；SQL 全部参数化。
- 密码 bcrypt 哈希、Cookie Fernet 加密，日志脱敏，不明文落盘；统一 JSON 错误格式 `{code, msg, data}`。
- 路径穿越防护、命令注入防护（subprocess 参数数组）、上传类型/大小校验、URL 域名白名单 + DNS 解析拒内网/回环、aria2 RPC 仅本机并带 secret。
- 写操作事务；防重复提交与竞态（同链接进行中任务拦截、`run_id` 执行实例令牌）。

---

## 5. 自动化测试

前置：服务已启动于 `127.0.0.1:8000`，且 `aria2c` 可执行（`bin/aria2c.exe` 或 PATH）。

| 测试 | 命令 | 最近一次结果 |
|---|---|---|
| 核心算法/适配器单元测试（链接提取分类、文件名清理、路径穿越、URL 白名单、状态机、脱敏、yt-dlp 输出编码兼容、B站解析真实调用、夸克错误分类/目录展开、夸克真实下载逻辑、保留天数清理逻辑与**自动清理窗口**、每文件进度 `task_files`/ETA/夸克进度映射、`.part`/`.torrent`/过期孤儿文件与夸克临时目录清理、**注册校验**、文件类型判定 `kind_of`） | `.venv/Scripts/python.exe tests/test_core.py` | **135 通过 / 0 失败** |
| API 集成测试（登录权限、**自助注册与校验**、**普通用户数据隔离**、**普通用户 Cookie 保存/脱敏/清除**、任务详情 ETA/队列位置/每文件进度、**文件视频预览与批量删除**、文件类型/大小筛选与统计、日志/导出隔离、解析历史、后台自动清理真实计时（临时实例）、保留天数清理接口与临时实例） | `.venv/Scripts/python.exe tests/test_api.py` | **139 通过 / 0 失败** |
| 前端真实浏览器冒烟（Chromium/Chrome：登录/注册页签、注册校验、自助注册→普通用户视图→保存 Cookie→日志隔离提示→退出、解析卡片与历史/剪贴板入口、任务详情 ETA/队列/每文件进度/复制失败原因/重试、文件库统计/筛选/复制路径/批量删除/预览、设置页自动清理说明、日志/用户管理权限、主题、窄屏、无 JS 错误） | `.venv/Scripts/python.exe tests/ui_smoke.py` | **80 通过 / 0 失败** |
| 空数据状态与交互（拦截接口返回空：仪表盘「暂无数据」、列表空状态、筛选、CSV 下载、toast、设置越界校验） | `.venv/Scripts/python.exe tests/ui_empty_states.py` | **11 通过 / 0 失败** |
| 390px 窄屏横向溢出检查（8 个页面 `scrollWidth == 390`，宽表格仅在 `.table-wrap` 内滚动） | `.venv/Scripts/python.exe tests/ui_overflow_check.py` | 8/8 页面无页面级横向溢出 |
| B站真实端到端（解析→建任务→yt-dlp 下载→合并/转码→文件库→仪表盘一致性） | `.venv/Scripts/python.exe tests/e2e_bilibili.py <URL> video\|audio` | 真实下载成功（见 `docs/VERIFICATION.md`） |

> 说明：`tests/test_api.py` 依赖真实网络做 B站解析探测，并在测试中创建/取消任务，属于集成测试，运行后会向数据库写入测试记录；交付前已重置为干净种子（见第 2 节重置命令）。

**项目结构**

```
backend/app/            后端（FastAPI）
  adapters/             bilibili.py（yt-dlp）/ bt.py（aria2 RPC+torrent）/ quark.py
  routers/              auth / users / parse / tasks / files / logs / settings / dashboard / export
  scheduler.py          后台调度、状态机、重启接管、取消清理
  models.py / db.py     SQLAlchemy 模型与种子脚本
  security.py           哈希、加密、脱敏、白名单、路径安全
  link_parser.py        链接提取与分类
  torrent_util.py       torrent bencode 解析
frontend/src/           Vue3 + Vite + ECharts 源码（views/components/stores/router/layouts）
frontend/dist/          已构建静态产物（由 FastAPI 托管）
tests/                  自动化测试与真实端到端脚本
bin/                    aria2c.exe / ffmpeg.exe / ffprobe.exe（内置）
data/                   linkhub.db、.secret_key、logs/（运行日志与 UI 截图）
downloads/              下载根目录（bilibili/、bt/、.metadata/、.torrents/、.aria2/）
docs/VERIFICATION.md    真实运行验证记录
```

---

## 6. 已知限制（如实说明）

1. **夸克下载依赖登录 Cookie 与网盘空间**：分享解析可匿名完成；**真实下载**（2026-12-29 已实测成功）依赖有效的登录态 Cookie（设置页配置，`member` 接口判定 `cookie_logged_in`），且会先把所选文件转存到网盘临时目录再取直链，转存期间占用用户网盘剩余空间（实测普通用户 10 GB 总容量；空间不足时任务明确失败 `quota`）。嵌套文件夹内文件已实测可转存下载；**超大文件（如 2.1 GB）的长时间下载与断点续传未实测（待验证）**；暂停/继续会重新下载；夸克接口为闭源 Web 接口，存在变化/风控风险，失败时返回 `auth_required`/`invalid`/`api_changed`/`quota`/`network` 明确原因，不伪造成功；删除的转存文件可能进入夸克回收站（未验证）。
2. **B站 Cookie 登录态与字幕下载未实测（待验证）**：高清晰度（如 1080P 需登录，720P 部分需大会员）受 B站策略限制；未绕过 DRM/会员；字幕选项已透传 yt-dlp 但未在真实账号下验证。
3. **qBittorrent 未实现**：BT 适配器仅实现本机 aria2 JSON-RPC（符合需求「优先 aria2 或 qBittorrent」二选一）。
4. **保留天数（`retention_days`）自动清理已实现**：后台调度线程默认每 3600 秒自动巡检一次（启动后延迟 8 秒先执行一次；可经 `LINKHUB_AUTO_PURGE_SEC` / `LINKHUB_AUTO_PURGE_GRACE_SEC` 覆盖），按保留天数清理**已完成 / 失败 / 已取消**且 `created_at` 早于阈值的任务，**同时删除其文件库记录与磁盘文件**，并清理夸克任务遗留的网盘临时转存目录、超过 24 小时的 `.part/.ytdl/.temp`、陈旧 `.torrent` 元数据缓存、陈旧解析记录与过期会话；仅当确有清理动作时写操作日志与通知超管。设置页「清理过期任务记录」按钮/`POST /api/tasks/purge-expired` 可立即手动触发。限制：进行中（downloading/queued/parsing）任务不清理；操作日志/登录日志仍只增不删；后台清理线程与调度线程同进程，多实例部署时不会互相协调（未做多实例验证，待验证）。
5. **BT 元数据超时**：设置项 `metadata_timeout_sec` 默认 600 秒；磁链元数据获取依赖 DHT/网络，冷门种子可能超时失败（有取消按钮）。
6. **BT 取消清理范围**：任务级取消清理 `downloads/bt/` 内该任务文件与 aria2 任务记录，不清理 `.metadata/` 中的 `.torrent`/`.aria2` 缓存残留（占用很小，属已知行为）；后台自动清理会删除早于保留阈值的 `.torrent` 元数据缓存，但 `downloads/.aria2/session.txt` 不做自动裁剪。
7. **普通用户 Cookie 与配额边界**：Cookie 按用户独立存储（`bili:{id}` / `quark:{id}`），任务只使用创建者本人的 Cookie；但下载根目录、最大并发、限速、保留天数为全局设置，普通用户不可修改；普通用户之间共享同一磁盘下载根目录（文件库记录按用户隔离，但磁盘文件物理上位于同一目录）。
7. **同路径文件复用文件库记录归属**：同一输出路径重复下载时复用文件库记录并更新归属到最近任务（避免重复记录）。
8. **种子文件库记录**：`示例视频.mp4`、`示例文档.pdf` 仅为演示用元数据，磁盘无实体文件（`exists=false`），点击下载返回 404「文件已被移动或删除」。
8.1 **B站中文标题文件名编码**：Windows 下 yt-dlp 输出中文路径已做 UTF-8 环境强制 + GBK 兜底解码（见 `docs/VERIFICATION.md` §5 #7）；若旧版本遗留「任务已完成但文件库缺失」的记录，服务启动时自愈按标题匹配自动补登记。
9. **仅单机部署**：默认监听 `127.0.0.1`；未实现多实例/外部对象存储/HTTPS 终止；会话存储在 SQLite，重启不丢失。
10. **界面内 `reduced-motion` 未做专门适配**；Chrome/Edge 最新版为主要目标浏览器。

---

## 7. 合规声明与免责声明

- 本系统仅用于**解析与下载用户拥有合法授权/有权访问的内容**；请遵守《中华人民共和国著作权法》《网络安全法》及相关法律法规、目标平台服务条款。
- **不绕过**任何 DRM、会员付费、付费墙与访问控制；B站高清晰度/大会员内容受平台策略限制，系统不提供破解手段。
- 严禁用于侵犯著作权、传播违法信息、批量抓取或任何非法用途；因使用本系统产生的一切法律责任由使用者自行承担。
- 夸克适配器仅模拟公开分享页的正常访问流程，不规避验证码/风控；接口变化或需验证码时返回明确错误并停止。
- 下载所得内容的版权归原权利人所有；请在下载后 24 小时内自行删除或仅用于个人学习研究。
- 系统默认只监听本机 `127.0.0.1:8000`，aria2 RPC 仅监听 `127.0.0.1:6800` 并启用 secret；请勿在无防护情况下暴露到公网。
- 初始管理员密码为交付文档中给出的固定值，**首次登录后请立即在「个人中心」修改**。

---

## 8. 常见问题

- **端口 8000 被占用**：结束占用进程或修改启动命令 `--port`。
- **aria2 RPC 未启动 / BT 失败**：确认 `bin/aria2c.exe` 存在或已安装 aria2 并加入 PATH；端口 6800 未被占用；查看 `data/logs/server.log`。
- **B站下载报 ffmpeg 相关错误**：确认 `bin/ffmpeg.exe`、`bin/ffprobe.exe` 存在或已在 PATH。
- **b23.tv 短链解析失败**：短链需能联网跳转，适配器跟随重定向并解析目标 BV 号。
- **导出文件中文乱码**：CSV 已带 UTF-8 BOM，Excel 可直接打开；如用其他工具请按 UTF-8 读取。

真实运行验证记录（含每条用例输出摘要、真实下载文件大小、重启恢复、已知缺陷修复前后对比）见 [`docs/VERIFICATION.md`](docs/VERIFICATION.md)。

---

## 9. 云端发布（单端口运行）

项目已做云沙箱适配，可按单端口 HTTP 服务发布：

- **入口**：`backend/app/main.py` 同时提供 API 与前端静态资源；除 `frontend/dist` 外，也会识别根目录 `web/` 下的构建产物（云沙箱只上传源码、排除 `frontend/dist` 与 `node_modules`，因此发布时使用 `web/` 中的预构建静态文件，二者内容一致，由 `frontend/dist` 复制而来）。
- **启动命令**：uvicorn 监听环境变量 `PORT` 并绑定 `0.0.0.0`：`python -m uvicorn app.main:app --host 0.0.0.0 --port "$PORT" --app-dir backend`（依赖安装：`pip install -r backend/requirements.txt`）。
- **数据目录**：默认 `data/` 与 `downloads/` 位于项目根；云环境建议用 `LINKHUB_DATA_DIR` / `LINKHUB_DOWNLOAD_DIR` 指向可写且持久化的目录。
- **初始管理员密码**：本地默认 `admin007` / 知识库外密码（见第 3 节）；云环境通过环境变量 `LINKHUB_ADMIN_PASSWORD` 指定初始密码，或设置 `LINKHUB_RANDOM_ADMIN_PASSWORD=1` 让首次启动生成随机密码并打印到启动日志；已有数据库不受影响。
- **云端限制（如实说明）**：云沙箱仅提供单个 HTTP 端口，外部二进制（`aria2c` / `ffmpeg` / `yt-dlp`）可能缺失；`aria2c` 已由程序启动时自动自举（apt → 多镜像 deb 解包 + 依赖补齐，见 `docs/VERIFICATION.md` §8.12），云端实测 `/api/parse/env` 为 `{"ytdlp":true,"aria2":true,"ffmpeg":true}` 且 BT RPC 可用；BT 真实下载速度取决于沙箱网络与做种情况（未做完整 BT 下载耗时验证）。云端可用于演示界面、注册登录、解析、任务管理、文件库与日志等功能。外部 CDN 脚本（访问统计）在离线环境可能加载失败，不影响主功能。

### 9.1 云端访问与安全提示（2026-12-29 已发布）

- 线上地址：`https://linkhub-download.app.workbuddy.host/?sharecode=6FSIXRNIAA`（WorkBuddy 应用「LinkHub 下载管理」，在「设置—数据管理—应用」中管理）。
- 云端包含本机当前数据（任务、文件库、下载产物、`data/.secret_key` 与加密 Cookie），且 `admin007`、`demo` 仍使用默认密码；**首次访问请立即修改管理员与 demo 密码**，如需对外分享请勿保留个人 Cookie。
- 云网关会改写 `Authorization` 头，故鉴权支持 `X-Auth-Token` 请求头（优先）与 `Authorization: Bearer`（兼容）；外部脚本调用请使用 `X-Auth-Token: <token>`。
- 每次重新发布会用本地 `data/` 与 `downloads/` 覆盖云端数据。
- **云端 B 站下载链路修复（第二轮发布）**：
  - 云沙箱环境与 certifi 内置 CA 包不一致导致 `CERTIFICATE_VERIFY_FAILED`：已让 `yt-dlp` 在证书校验失败时自动改用系统 CA 库（`--compat-options no-certifi`，仍做完整 TLS 校验），证书模式持久化到 settings（`bili_cert_mode`），下载阶段默认优先系统 CA 库、失败回退 certifi。
  - 二进制解析修正：`config.py` 不再把 Windows 版 `bin/ffmpeg.exe` / `bin/aria2c.exe` 误判为 Linux 可用（优先 `PATH`）；`aria2c` 现已通过云端自举可用（见 §9.2 / VERIFICATION §8.12）。
  - 仅音频：无 ffmpeg 时直接下载原始音频流不转码；有 ffmpeg（云端 PATH 自带）时正常转 MP3；下载参数增加 `--no-continue`，失败任务自动清理残留产物（修复重试时 `HTTP 416`）；失败原因写入 `yt-dlp` 末尾错误行便于定位。

### 9.2 云端 aria2 自举与平台共享 Cookie（2026-12-29 下午，第三轮发布）

- **云端 aria2 自举**：新增 `backend/app/aria2_bootstrap.py`，启动时按「PATH/缓存 → `apt-get` → 多镜像（清华/阿里云/中科大/deb.debian.org）下载 Debian deb 解包」顺序准备 Linux 版 `aria2c`，并用 `ldd` 检测缺失动态库按需补齐（`libssh2.so.1` 等）；`/api/parse/env` 与 `adapters/bt.py` 改为运行时解析，`find_aria2c()` 在 Linux 下以 `aria2c --version` 校验，避免误报。仅超管可访问 `GET /api/parse/aria2-diagnose`（平台/架构/镜像/缺失库/最近结果）与 `POST /api/parse/aria2-selftest`（临时目录从零安装自检）。
- **线上验证（2026-12-29）**：`/api/parse/env` = `{"ytdlp":true,"aria2":true,"ffmpeg":true}`；`POST /api/parse/aria2-selftest` 返回 `ok=true, how=deb, runnable=true, version=["aria2 version 1.37.0"]`；`POST /api/parse/bt/metadata` 返回 `metadata_pending` + gid（aria2c 已拉起并通过 RPC 响应，测试元数据已取消）。
- **平台共享 Cookie 回退**（`cookie_store.py`）：未配置个人 Cookie 的普通用户，在超管开启「平台共享 Cookie」后可回退使用平台共享 Cookie（B 站/夸克解析与下载），个人 Cookie 始终优先；共享明文不下发前端，仅返回脱敏状态；开关与共享 Cookie 仅超管可改。
- **短时下载票据**：`POST /api/files/{id}/ticket`（10 分钟有效，绑定文件与归属）→ `GET /api/files/download-by-ticket/{token}` 原生下载，文件库与任务详情下载按钮均已接入，失败回退 Blob。
- 测试：`test_core.py` **154/0**、`test_share_and_ticket.py` **24/0**、`test_aria2_bootstrap.py` **31/0**；详细记录见 `docs/VERIFICATION.md` §8.11 / §8.12。
  - 云端实测（2026-12-29 下午）：B 站解析 200（1080P/720P/480P/360P）；直接创建 720P 合并任务 completed（mp4 5,826,477 B）；直接创建仅音频任务 completed（mp3 2,809,600 B）；验证任务与临时产物已清理，线上仍为 9 任务 / 4 文件。
  - 启动命令端口修正：平台健康检查使用 3000 端口，发布用 `--port ${PORT:-3000}`。
