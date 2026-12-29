# LinkHub · 链接解析与下载任务管理系统

> 单机部署的链接解析与下载任务管理 Web 应用：粘贴文本自动提取 B站 / 抖音 / 微信视频号 / 夸克 / 磁力链接（或上传 `.torrent`）→ 解析确认 → 调度下载 → 任务中心 / 文件库 / 仪表盘 / 日志 / 设置 / 用户管理 一体化。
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
- 大输入框粘贴多条文本 → 自动提取并分类：B站（`bilibili.com`、`b23.tv`、`m.bilibili.com`）、抖音（`v.douyin.com` 短链、`www.douyin.com/video/<id>`、`www.douyin.com/note/<id>`、`www.iesdouyin.com/share/...`）、**微信视频号**（仅公开分享链接 `https://weixin.qq.com/sph/<id>`，可夹在分享文案中，自动提取第一个合法链接并去尾部中文/英文标点）、夸克（`pan.quark.cn`）、磁力（`magnet:?xt=urn:btih:...`，32/40 位 hex）；非 `http(s)` 协议或伪造相似域名不识别（`http://weixin.qq.com/...`、`weixin.qq.com.evil.com`、非 `/sph/` 路径均拒绝）。
- 上传 `.torrent`（仅限 `.torrent` 后缀、bencode 校验、≤ 20MB）。
- 不支持的链接明确提示「不支持的链接类型」并展示原因，不进入任务队列。
- 卡片展示：
  - B站：标题 / 封面 / 时长 / 清晰度（1080P/720P/480P/360P，标注是否需大会员）/「仅音频」勾选；
  - 抖音：标题 / 封面 / 作者 / 时长 / 类型（视频或图文笔记）/ 分辨率 / 音乐；视频展示无水印清晰度档位（540P/720P/1080P/2K，含探测到的文件大小与「最佳」标记，点击切换），图集展示前 12 张无水印原图缩略图并标注总张数；
  - 微信视频号：单条公开分享视频（封面 / 标题 / 描述 / 作者 / 时长 / 分辨率 / 清晰度档位 H.264（默认优先）→ 默认清晰度 → H.265，点击切换），提示「视频直链有时效，任务开始时重新解析」；缺凭证时明确提示「视频号解析凭证缺失或已失效，请在设置中更新元宝 Cookie」；
  - 夸克：递归展开文件夹后的文件列表勾选（显示文件相对路径与总大小；Cookie 登录态有效性提示）；
  - BT：文件列表勾选 / 总大小 / 元数据获取中可取消。
- 确认后创建任务；同一链接已有进行中任务时提示防重复（普通用户仅与本人任务比对，互不影响）。
- **解析历史与最近链接**：`GET /api/parse/history` 返回本人最近 20 条解析记录与最近 30 个解析过的链接（**严格按登录用户 `created_by == user.id` 隔离**）；页面展示「最近解析过的链接」快捷标签（点击即重新提取）与可展开的解析历史列表（支持「复用」）。**隔离加固**：新增全局 `NoStoreApiMiddleware`，对全部 `/api/*` 响应强制 `Cache-Control: no-store, no-cache, must-revalidate, private, max-age=0`、`Pragma: no-cache`、`Expires: 0` 并在 `Vary` 追加 `X-Auth-Token, Authorization, Cookie`，避免云边缘/CDN 按 URL 复用带用户态的 GET JSON；前端 `ParseView` 在登录用户 id 变化时清空 `recentLinks/historyList/cards` 并重新拉取。
- **从剪贴板识别**：点击「📋 从剪贴板识别」读取剪贴板文本并自动提取链接；浏览器不支持或拒绝授权时降级提示手动粘贴（Ctrl+V）。
- **输入提示与友好错误**：空输入 / 超过 19000 字符即时提示；解析、解析卡片加载、创建任务、种子文件上传的错误统一经 `friendlyError()` 转换为人能看懂的原因（如「分享链接已失效」「B站 Cookie 已失效或未登录」「网络连接失败」），并保留「（原始信息：…）」便于排查。

### 4.3 五类适配器
- **B站**（yt-dlp，参数数组调用 subprocess）：b23.tv 短链跳转、清晰度选择、仅音频（m4a→ffmpeg 转 MP3）、字幕语言可选、Cookie 在设置页配置（加密存储、脱敏展示）。不绕过 DRM / 大会员 / 付费内容。
- **抖音**（自研适配器 `backend/app/adapters/douyin.py`，**未封装 yt-dlp**）：yt-dlp 2026.12.12 的 `DouyinIE` 仅支持 `www.douyin.com/video/<id>`，且其 `aweme/detail` 接口未登录返回 403 `Blocked by ArgusSecurityPlugin Uifid Not Found`，`iesdouyin.com/share/video/<id>/` 报 `Unsupported URL`，故改用移动端分享页 SSR 解析：
  - **解析流程**：`v.douyin.com/<code>` 短链跟随 302 到 `www.iesdouyin.com/share/{video|note}/<aweme_id>/`，读取 HTML 内嵌 `window._ROUTER_DATA`（`json.JSONDecoder.raw_decode` 稳健解析；视频与图集分享页均可能落在 `/share/note/`，按数据结构判定 `is_note`）；遇到风控挑战页（约 2.5KB 无 `_ROUTER_DATA` 的 argus 验证页）时先访问 `https://www.douyin.com/` 暖身（会话自动保存 `__ac_nonce`/`ttwid`）再重试两种分享页各一次，仍失败返回 `[blocked]`（不伪造成功）。错误码：`invalid`（链接无作品 ID）/ `blocked`（风控验证页）/ `api_changed`（页面结构异常）/ `expired`（作品不存在、已删除、私密）/ `region` / `network` / `cancelled`。
  - **视频无水印**：使用 `https://aweme.snssdk.com/aweme/v1/play/?line=0&logo_name=aweme_diversion_search&video_id=<uri>&ratio=<540p|720p|1080p|1440p>`（`play` 无水印，`playwm` 带水印不使用）；4 个档位并行 `Range: bytes=0-0` 读取 `Content-Range` 探测大小，按大小去重（实测 1440p 与 1080p 同一文件），最佳档位标记 `best`，全部探测失败时退化为默认 720p 单档；档位命名 `540p→标清 540P`、`720p→高清 720P`、`1080p→超清 1080P`、`1440p→2K 1440P`；已用 ffmpeg 抽帧人工确认无 watermark。下载输出 `downloads/douyin/<标题>[_<ratio>].mp4`。
  - **图集无水印**：取 `images[].url_list` 中的 `.jpeg`/`.jpg` 原图（`download_url_list` 为带 `dy-water-v2` 水印的 webp，不使用），逐张流式写入 `downloads/douyin/<标题>_01.jpg`、`_02.jpg`…；任务进度按张数计（`file_progress` 预填「图片 N」）。
  - **Cookie 与共享**：设置页支持个人抖音 Cookie（`douyin:{user_id}`）与超管「平台共享抖音 Cookie」（`douyin:shared`），解析/下载统一走 `cookie_store.resolve_cookie("douyin", user)`（个人优先 → 平台共享（超管开启开关时）→ 无）；分享页公开作品通常无需 Cookie，Cookie 仅作为风控时的兜底。Cookie 明文不下发前端，仅返回脱敏状态与生效来源。
  - **下载实现**：`.part` 临时文件流式写入（0.3s 进度回调节流、支持限速与取消），完成后原子替换；HTTP 403/404 → `expired`，其它非 200/206 → `network`；取消/失败清理 `.part`。任务暂停/继续对抖音任务重新下载（不续传）。
  - **如实说明**：抖音接口为闭源分享页结构，存在改版与风控风险；高频解析触发验证页时返回 `[blocked]` 并提示稍后重试或配置 Cookie；**云端（Linux 沙箱）对抖音各域名的可达性与风控情况待验证**（见 §6 与 `docs/VERIFICATION.md` §8.13）。
- **微信视频号**（自研适配器 `backend/app/adapters/sph.py`，**纯 HTTP，不依赖本机微信客户端/系统代理/根证书/外部程序**）：
  - **范围**：仅「分享→复制链接」得到的公开分享视频（`https://weixin.qq.com/sph/<id>`，可夹在分享文案中；`normalize_share_link` 提取第一个合法链接并剥离尾部中英文标点，只接受 https + 主机精确 `weixin.qq.com` + 路径 `/sph/<id>`，其他域名/协议/路径直接拒绝，不把任意 URL 当分享链接请求）；不支持主页批量、合集、直播、私密视频。
  - **解析流程**：① `POST https://yuanbao.tencent.com/api/weixin/get_parse_result`，JSON `{"type":"video_channel_url","url":"<分享链接>","scene":1}`，携带用户保存的腾讯元宝登录 Cookie 与 Chrome UA / Origin / Referer；取 `data.wx_export_id` 为 exportId，取 `data.playable_url` 查询参数中的 `token`、`eid`。② `POST https://channels.weixin.qq.com/finder-preview/api/feed/get_feed_info?_rid=<unix秒hex-8位随机hex>&_pageUrl=https:%2F%2Fchannels.weixin.qq.com%2Ffinder-preview%2Fpages%2Ffeed`，JSON `{"baseReq":{"generalToken":token},"exportId":exportId}`，Referer 为带 `token/eid` 的预览页地址；读取 `data.feedInfo`。③ 从 `feedInfo`（`objectDesc.media[0]` / `media` / `objectDesc` 多结构兼容）提取标题、描述、封面、作者、时长（>100000 视为毫秒换算）、宽高；视频直链按 `h264VideoInfo.videoUrl` → `videoUrl` → `h265VideoInfo.videoUrl` 顺序选取并去重，默认 `best` 为 h264；**不做 ISAAC 解密**。
  - **直链时效**：预览接口 `probe()` 只返回元数据与清晰度档位，**不向前端/任务下发视频直链**；`download_share()` 在下载开始时重新调用 `_probe_full()` 解析获取最新直链，任务 `options` 仅保存 `share_url` 与 `quality_id`（以及 `quality_label`/大小/时长等展示信息），`/api/parse/confirm` 会剔除 `video_url`/`playable_url`/`token`/`eid`。
  - **下载**：Chrome UA + `Referer: https://channels.weixin.qq.com/` 流式下载（**不带元宝 Cookie**），写入 `downloads/sph/<标题>[_h264|_h265].mp4.part` 后原子 `os.replace` 为 `.mp4`；支持 0.3s 节流进度、限速、取消（`stop_cb` → `cancelled`）、失败/取消清理 `.part`、同名文件自动加 ` (1)` 后缀；文件名经 `sanitize_filename` 清洗并限制长度（≤150）；直链 404 → `expired`，401/403 → `auth_required`（明确文案），其他非 200/206 → `network`。
  - **错误分类**：`auth_required`（缺 Cookie、元宝/视频号 401/403 或响应体含未登录/登录失效/过期语义，统一文案「视频号解析凭证缺失或已失效，请在设置中更新元宝 Cookie」）、`invalid`（链接非法/无导出信息/无可下载视频流）、`unsupported`（http 或非 `/sph/` 路径）、`api_changed`（非 JSON、缺 data/feedInfo/playable_url 缺 token、直链指向内网或非法地址）、`network`、`expired`、`cancelled`；第三方响应做结构与类型校验并设 20s 连接 / 30s 读取超时，不伪造成功。
  - **Cookie**：仅支持**个人视频号 Cookie**（`settings.cookies["wechat:<uid>"]`，腾讯元宝 `yuanbao.tencent.com` 登录 Cookie，Fernet 加密、脱敏展示、可清除），设置请求字段 `wechat_cookie`；`resolve_cookie("wechat", user)` 个人优先（未做平台共享，规格未要求）；普通登录用户可保存/清除自己的 Cookie，全局设置仍仅超管可改；Cookie 不写日志、不回显明文、不以明文入库。
  - **如实说明**：元宝解析接口与视频号 feed 预览接口均为第三方闭源接口，存在改版/风控风险；**真实元宝 Cookie 与真实分享链接的端到端解析/下载尚未实测（待用户用真实 Cookie 验证）**，离线与 mock 测试已覆盖全部契约。
- **夸克**：分享链接解析（匿名即可列出元数据；根目录为文件夹时自动递归展开，深度上限 6 层、单目录 20 页、总计 1000 个文件）与**真实下载**（需登录态 Cookie，见下）；Cookie Fernet 加密存储、界面与日志脱敏；Cookie 失效 / 分享不存在 / 接口变化 / 空间不足返回明确错误码（`auth_required` / `invalid` / `api_changed` / `quota` / `network`），**不伪造成功**；解析结果附带 `cookie_logged_in` 提示当前保存的 Cookie 是否仍为登录态。
  - **真实下载流程**（2026-12-29 实测可用）：校验登录态（`member` 接口）→ 网盘剩余容量预检 → 在网盘根目录创建独立临时目录 `LinkHub临时转存-<随机后缀>` → 将所选文件逐个转存进临时目录（`share/sharepage/save` 后轮询 `task`，实测根目录与嵌套文件夹内文件均成功）→ `file/download` 取直链（校验直链必须为 `*.quark.cn` 域名，防止 Cookie 外泄）→ 带 Cookie 流式下载到本地 `.part` 临时文件、校验字节数后原子替换为最终文件 → 无论成功/失败/取消均在收尾清理本地 `.part` 与网盘临时目录（任务 `options.quark_temp_fid` 持久化，取消/失败/重启后可兜底清理）。
  - 说明：转存期间会**临时占用用户网盘空间**（下载完成即释放）；空间不足时任务明确失败并提示所需/剩余空间。暂停/取消会中止流式下载并清理未完成文件，继续会重新下载（不续传）。夸克删除的文件可能进入其回收站（未验证）。
- **BT**（优先本机 aria2 JSON-RPC，仅监听 127.0.0.1；qBittorrent 未实现）：磁链两阶段元数据（`bt-metadata-only` 保存 `.torrent` → 读取文件列表并清理探测任务）、可选文件、暂停/继续/取消/重试、完成后停止做种（`--seed-time=0`）、启动依赖检查与安装指引。

### 4.4 下载任务中心（`/tasks`）
- 字段：任务号、类型、标题、文件名、总大小、已下载、进度、速度、状态、错误信息、创建人、创建时间、完成时间、原始链接。
- 状态机：`待解析 → 解析中 → 待确认 → 排队 → 下载中 → 已暂停/已完成/失败/已取消`，非法流转返回 400（如对已完成任务 pause/resume/retry）。
- 操作：暂停 / 继续 / 取消 / 重试 / 删除；取消后清理未完成临时文件（B站：tracked 产物与 `.part/.ytdl/.temp`；BT：aria2 任务文件及目录内对应文件；夸克：本地 tracked 文件与 `.part`，并清理网盘临时转存目录；抖音：`downloads/douyin/` 内 tracked 产物与 `.part/.temp`，不误删其他任务文件；视频号：`downloads/sph/` 内 tracked 产物与 `.part/.temp`，不误删其他任务文件）；删除任务同步删除其每文件进度记录（`task_files`），文件库产物保留。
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
  - **个人信息与 Cookie**：任何登录用户均可保存、清除**自己的** B站 / 夸克 / 抖音 / 视频号 Cookie（按 `bili:{user_id}` / `quark:{user_id}` / `douyin:{user_id}` / `wechat:{user_id}` 独立 Fernet 加密存储，界面脱敏展示），任务解析与下载使用**任务创建者本人**的 Cookie；卡片内附「如何获取 Cookie」可折叠简易教程（视频号：登录 `yuanbao.tencent.com` 后 F12 Network 任意请求 Copy as cURL 取 `Cookie` 串）；改设置记操作日志（Cookie 修改脱敏）；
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
| 核心算法/适配器单元测试（链接提取分类、文件名清理、路径穿越、URL 白名单、状态机、脱敏、yt-dlp 输出编码兼容、B站解析真实调用、夸克错误分类/目录展开、夸克真实下载逻辑、保留天数清理逻辑与**自动清理窗口**、每文件进度 `task_files`/ETA/夸克进度映射、`.part`/`.torrent`/过期孤儿文件与夸克临时目录清理、**注册校验**、文件类型判定 `kind_of`） | `.venv/Scripts/python.exe tests/test_core.py` | **154 通过 / 0 失败** |
| 微信视频号解析与下载（**全程 mock，不请求任何真实第三方接口**：链接规范化/分享文案提取/尾部标点/非法域名与路径拒绝、`link_parser` 识别、缺 Cookie 与元宝/feed/视频流 401/403 统一凭证文案、成功解析字段与清晰度顺序 h264→default→h265、feed 非 JSON/无 data/无 feedInfo/缺 token/无视频流/非法直链等异常分类、下载开始时重新解析取最新直链与 Chrome UA + 视频号 Referer 头、`.part` 原子替换/取消/中断/404 清理、文件名清理与长度、`/api/parse/sph` 与 `/api/parse/confirm`、调度器完成/失败/取消清理/自愈、普通用户保存清除个人视频号 Cookie（加密/脱敏/互不可见/全局设置 403）、解析历史隔离与 `Cache-Control: no-store`） | `.venv/Scripts/python.exe tests/test_sph.py` | **135 通过 / 0 失败** |
| 抖音解析与下载（链接分类/协议校验、`window._ROUTER_DATA` 解析与 `</script>` 干扰、挑战页暖身重试、无水印 play 档位探测去重与标签、图集无水印 jpeg 优选、流式下载 `.part`/取消/HTTP 错误码、个人+共享 Cookie 回退、调度器视频/图集任务完成与取消清理、启动自愈补登记、`/api/parse/douyin` 与设置接口、可选外网冒烟） | `LINKHUB_SKIP_NET=1 .venv/Scripts/python.exe tests/test_douyin.py`（不加该变量则同时跑真实外网 probe） | **117 通过 / 0 失败**（离线）；**121 通过 / 0 失败**（含 2 条真实外网 probe） |
| API 集成测试（登录权限、**自助注册与校验**、**普通用户数据隔离**、**普通用户 Cookie 保存/脱敏/清除**、任务详情 ETA/队列位置/每文件进度、**文件视频预览与批量删除**、文件类型/大小筛选与统计、日志/导出隔离、解析历史、后台自动清理真实计时（临时实例）、保留天数清理接口与临时实例） | `.venv/Scripts/python.exe tests/test_api.py` | **139 通过 / 0 失败** |
| 前端真实浏览器冒烟（Chromium/Chrome：登录/注册页签、注册校验、自助注册→普通用户视图→保存 Cookie→日志隔离提示→退出、解析卡片与历史/剪贴板入口、**视频号分享文案识别与无 Cookie 凭证提示**、任务详情 ETA/队列/每文件进度/复制失败原因/重试、文件库统计/筛选/复制路径/批量删除/预览、设置页自动清理说明、**视频号 Cookie 区块与 4 个 Cookie 教程**、日志/用户管理权限、主题、窄屏、无 JS 错误） | `.venv/Scripts/python.exe tests/ui_smoke.py` | **84 通过 / 0 失败** |
| 空数据状态与交互（拦截接口返回空：仪表盘「暂无数据」、列表空状态、筛选、CSV 下载、toast、设置越界校验） | `.venv/Scripts/python.exe tests/ui_empty_states.py` | **11 通过 / 0 失败** |
| 390px 窄屏横向溢出检查（8 个页面 `scrollWidth == 390`，宽表格仅在 `.table-wrap` 内滚动） | `.venv/Scripts/python.exe tests/ui_overflow_check.py` | 8/8 页面无页面级横向溢出 |
| B站真实端到端（解析→建任务→yt-dlp 下载→合并/转码→文件库→仪表盘一致性） | `.venv/Scripts/python.exe tests/e2e_bilibili.py <URL> video\|audio` | 真实下载成功（见 `docs/VERIFICATION.md`） |

> 说明：`tests/test_api.py` 依赖真实网络做 B站解析探测，并在测试中创建/取消任务，属于集成测试，运行后会向数据库写入测试记录；交付前已重置为干净种子（见第 2 节重置命令）。

**项目结构**

```
backend/app/            后端（FastAPI）
  adapters/             bilibili.py（yt-dlp）/ bt.py（aria2 RPC+torrent）/ quark.py / douyin.py（移动端分享页 SSR + 无水印 play 流）/ sph.py（微信视频号：元宝解析 + 视频号 feed 预览 + 直链流式下载）
  middleware.py         NoStoreApiMiddleware（/api/* 响应禁缓存 + Vary 鉴权头，防边缘缓存串号）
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
downloads/              下载根目录（bilibili/、bt/、quark/、douyin/、sph/、.metadata/、.torrents/、.aria2/）
docs/VERIFICATION.md    真实运行验证记录
```

---

## 6. 已知限制（如实说明）

1. **夸克下载依赖登录 Cookie 与网盘空间**：分享解析可匿名完成；**真实下载**（2026-12-29 已实测成功）依赖有效的登录态 Cookie（设置页配置，`member` 接口判定 `cookie_logged_in`），且会先把所选文件转存到网盘临时目录再取直链，转存期间占用用户网盘剩余空间（实测普通用户 10 GB 总容量；空间不足时任务明确失败 `quota`）。嵌套文件夹内文件已实测可转存下载；**超大文件（如 2.1 GB）的长时间下载与断点续传未实测（待验证）**；暂停/继续会重新下载；夸克接口为闭源 Web 接口，存在变化/风控风险，失败时返回 `auth_required`/`invalid`/`api_changed`/`quota`/`network` 明确原因，不伪造成功；删除的转存文件可能进入夸克回收站（未验证）。
2. **B站 Cookie 登录态与字幕下载未实测（待验证）**：高清晰度（如 1080P 需登录，720P 部分需大会员）受 B站策略限制；未绕过 DRM/会员；字幕选项已透传 yt-dlp 但未在真实账号下验证。
3. **qBittorrent 未实现**：BT 适配器仅实现本机 aria2 JSON-RPC（符合需求「优先 aria2 或 qBittorrent」二选一）。
3.1 **抖音为自研分享页解析，存在平台改版与风控风险**：不使用 yt-dlp（其 `DouyinIE` 当前不支持公开视频且 `aweme/detail` 未登录 403 Argus）。优点是无水印（视频 `play` 流、图集 `url_list` jpeg 原图）且无需 Cookie；限制：高频率解析会触发验证页（返回 `[blocked]`，需稍后重试或配置个人/共享抖音 Cookie）；分享页结构变更会返回 `[api_changed]` 需适配；仅支持公开作品（私密/仅好友/需登录内容不支持）；图集按 `url_list` 取原图（实测 4 图均为 jpeg 无水印）；视频不合并音轨之外的转码（MP4 直下）；暂停/继续重新下载不续传；**云端（Linux 沙箱）抖音解析与下载尚未实测（待验证）**，见 `docs/VERIFICATION.md` §8.13。
3.2 **微信视频号依赖腾讯元宝 Cookie 与第三方接口稳定性**：仅支持「分享→复制链接」得到的公开分享链接（`https://weixin.qq.com/sph/<id>`），不支持主页批量、合集、直播、私密视频；解析/下载需要用户在「设置」中保存自己的腾讯元宝登录 Cookie（`wechat:<uid>`，按用户加密隔离，不支持平台共享），Cookie 缺失或过期返回 `[auth_required] 视频号解析凭证缺失或已失效，请在设置中更新元宝 Cookie`；视频直链有时效，任务开始下载时会重新解析（不做 ISAAC 解密）；元宝/视频号接口为闭源接口，改版时返回 `[api_changed]` 需适配；**使用真实元宝 Cookie 与真实分享链接的端到端解析/下载尚未实测（待用户验证）**；离线与 mock 测试已覆盖全部契约（`tests/test_sph.py` 135/0）。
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
- 抖音适配器仅访问公开分享页（`v.douyin.com` → `www.iesdouyin.com/share/...`）与公开无水印播放地址，不登录、不绕过验证码/风控；遇验证页返回 `[blocked]` 并停止，不伪造成功。下载内容仅供个人学习研究，请勿二次分发或用于商业用途。
- 视频号适配器仅处理用户粘贴的公开分享链接，通过用户本人保存的腾讯元宝登录 Cookie 调用元宝解析接口与视频号公开预览接口获取元数据与视频直链，不做 ISAAC 解密、不绕过登录/私密/付费限制、不支持直播与批量抓取；接口变化或凭证失效时返回明确错误并停止。下载内容仅供个人学习研究，请勿二次分发或用于商业用途。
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

### 9.3 抖音解析与下载（2026-12-29 晚，第四轮发布）

- **适配器**：新建 `backend/app/adapters/douyin.py`（移动端分享页 `window._ROUTER_DATA` 解析 + 无水印 `play` 流 4 档并行探测 + 图集 jpeg 原图逐张下载 + 挑战页暖身重试 + `.part` 流式下载/取消/限速），并在 `adapters/__init__.py` 注册。
- **后端接入**：`POST /api/parse/douyin`（解析 + 写 `ParseRecord(source_type=douyin)` 与操作日志，失败写 `action=probe_douyin result=failure`）；`/api/parse/confirm` 对 `douyin` 补齐 `options.aweme_id`；`link_parser.classify_link` 增加协议校验（仅 `http/https`）；`scheduler.py` 新增 `_run_douyin_task`（视频/图集任务、`meta_cb` 预填 `TaskFile`/大小/档位、`progress_cb` 按张或按字节、失败/取消/成功状态与通知、`_register_files("douyin")`），`cancel_task` 清理 `downloads/douyin/` 内 tracked 产物与 `.part/.temp`（不误删其他文件），`_self_heal_bilibili_files` 泛化为同时自愈 bilibili/douyin；`cookie_store.SHARED_KEYS` 增加 `douyin:shared`；`settings.py`/`schemas.py` 支持个人与共享抖音 Cookie（脱敏 + `effective_douyin_cookie_source`）；`export.py` 类型标签增加「抖音」。
- **前端**：`ParseView.vue` 新增抖音卡片（视频档位切换/大小/最佳标记，图集缩略图与张数）；`SettingsView.vue` 新增抖音个人 Cookie 与超管平台共享抖音 Cookie 卡片；`TasksView/FilesView/LogsView` 来源筛选与标签；`utils/format.js` 增加 `blocked/expired/region` 友好错误与抖音来源标签图标；已 `npm run build` 并同步 `web/`。
- **测试**：新建 `tests/test_douyin.py`（离线 **117 通过 / 0 失败**；含真实外网冒烟共 **121 通过 / 0 失败**）；回归 `test_core.py` **154/0**、`test_share_and_ticket.py` **24/0**、`test_aria2_bootstrap.py` **31/0**、`ui_smoke.py` **80/0**（教程数量断言更新为 3 个，含抖音）。
- **本机端到端实测（2026-12-29 晚）**：
  - 视频短链 `https://v.douyin.com/w0lH3Az4GAc/`：解析 1.23s，标题「容颜会老去，优雅永不过时。#民俗活动 …」；档位 540p 3,562,273 B / 720p 4,155,893 B / 1080p 5,308,152 B（best=1080p）；`/api/parse/confirm` 创建任务 `T-d237d08a0940` → completed，进度 100%，`downloads/douyin/…_1080p.mp4` 5,308,152 B（ffprobe 时长 12.83s，mov/mp4），`FileItem` 登记 `exists=true`，票据下载 200（5,308,152 B，`video/mp4`）。
  - 图集短链 `https://v.douyin.com/G8Oggg_IXMA/`：解析 200，`is_note=true`，4 张无水印 jpeg；任务 `T-5e2c2d83857b` → completed，产物 `…_01.jpg`~`…_04.jpg`（118,655 / 139,759 / 120,076 / 123,577 B），4 条 `FileItem` 全部 `exists=true`，`/api/files/8/preview` 200 `image/jpeg`。
  - Cookie：admin007 保存个人抖音 Cookie 脱敏显示 + `effective=user`；超管保存共享抖音 Cookie 后 demo 用户 `effective=shared` 且响应不含明文；demo 修改共享 Cookie 403；demo 保存个人后 `effective=user`；清除后恢复。测试完成后已用测试前备份恢复本地数据库与 `downloads/`（恢复为 3 用户 / 9 任务 / 4 文件，`bili:shared`/`quark:shared` 保留，无 `douyin:*` 残留）。
- **云端**：重新发布后线上抖音解析与下载结果见 `docs/VERIFICATION.md` §8.13（云端可达性与风控以实测为准，未实测项标注「待验证」）。

### 9.4 微信视频号解析与下载 + 解析历史隔离加固（2026-12-29，第五轮发布）

> 状态如实标注：本轮改动已在本地完成并通过本地测试（`tests/test_sph.py` **135 通过 / 0 失败**、`ui_smoke.py` **84 通过 / 0 失败**、其余回归套件全部通过），**已重新发布到线上（第五轮，2026-12-29 晚）**；真实腾讯元宝 Cookie 与真实视频号分享链接的端到端解析/下载**尚未实测，待用户验证**（测试全程 mock，未真实请求第三方接口）。

- **新增文件**：
  - `backend/app/adapters/sph.py`：纯 HTTP 视频号适配器（不依赖微信客户端、系统代理、根证书或外部可执行程序）。链接规范化 `normalize_share_link`（仅允许 `https://weixin.qq.com/sph/<id>`，忽略分享文案与尾部中英文标点、去 query/fragment，非白名单域名不请求）；`probe` 走「元宝 `get_parse_result` 取 `wx_export_id` 与 `playable_url` 中 `token/eid` → `get_feed_info` 取 `feedInfo`」，清晰度按 `h264VideoInfo.videoUrl`（`h264`，默认优先）→ `videoUrl`（`default`）→ `h265VideoInfo.videoUrl`（`h265`）顺序；返回前端的数据不含视频直链；`download_share` 开始下载时**重新解析取最新直链**，Chrome UA + `Referer: https://channels.weixin.qq.com/` 流式写 `.part` 后原子替换，支持进度/限速/取消/失败清理/重名去重；错误分类 `auth_required / invalid / unsupported / api_changed / network / expired / cancelled`，凭证缺失或 401/403 统一文案「视频号解析凭证缺失或已失效，请在设置中更新元宝 Cookie」。
  - `backend/app/middleware.py`：`NoStoreApiMiddleware`，对全部 `/api/*` 响应设置 `Cache-Control: no-store, no-cache, must-revalidate, private, max-age=0`、`Pragma: no-cache`、`Expires: 0`，并将 `X-Auth-Token, Authorization, Cookie` 追加进 `Vary`。
  - `tests/test_sph.py`：视频号单元/路由/调度器/隔离测试（135 项）。
- **修改的后端文件**：`routers/parse.py`（新增 `POST /api/parse/sph`；`/api/parse/confirm` 增加 `sph` 分支，`options` 只保存 `share_url/quality_id/quality_label/total_size/duration/cover/uploader` 并剔除 `video_url/playable_url/token/eid`；`/api/parse/history` 对所有用户只返回本人记录）、`routers/settings.py` 与 `schemas.py`（`wechat_cookie` 字段，个人 Cookie key `wechat:<uid>`，Fernet 加密、脱敏、`effective_wechat_cookie_source`，`DELETE /api/settings/cookie/wechat`；普通用户可保存/清除自己的视频号 Cookie，全局设置与共享 Cookie 仍仅超管可改）、`scheduler.py`（`_run_sph_task`、`cancel_task` 清理 `downloads/sph/` 内 tracked 产物与 `.part/.temp` 且不误删其他文件、自愈登记、`wechat_cookie` 解析）、`link_parser.py`（识别 `https://weixin.qq.com/sph/<id>`，其它微信链接提示仅支持公开分享链接）、`config.py`（`ALLOWED_SPH_DOMAINS`）、`export.py`（来源标签「视频号」）、`adapters/__init__.py`（注册 `sph`）、`main.py`（挂载禁缓存中间件）。
- **前端**：`api/index.js` 新增 `parseSph`；`utils/format.js` 新增 `sph` 来源标签/图标与凭证类错误直出；`ParseView.vue` 支持视频号链接识别、视频号卡片（封面/标题/描述/作者/时长/清晰度与大小/默认优先标记/凭证提示/重试）与确认；`SettingsView.vue` 新增「视频号 Cookie（腾讯元宝）」配置区块与获取说明；`TasksView/FilesView/LogsView` 增加「视频号」筛选项与标签；`ParseView.vue` 监听当前登录用户变化，切换账号即清空解析历史/最近链接/卡片并重新拉取。已 `npm run build` 并清空重建 `web/`（`web/assets` 23 个文件，无旧 hash 残留）。
- **测试结果**：
  - `tests/test_sph.py` **135 通过 / 0 失败**（链接规范化、缺 Cookie 与 401/403、成功解析字段与清晰度顺序、feed/元宝各类异常、下载时重新解析且不使用旧直链、Chrome UA + Referer、文件名清洗与重名、取消/中途失败清理 `.part`、`/api/parse/sph` 与 `/api/parse/confirm`、普通用户保存/清除个人 Cookie 权限、调度器完成/失败/取消清理/自愈、三用户历史与日志/导出/仪表盘互不可见、响应头 `no-store` 与 `Vary`）。
  - 回归：`test_core.py` **154/0**、`test_douyin.py` **117/0**（离线）、`test_share_and_ticket.py` **24/0**、`test_aria2_bootstrap.py` **31/0**；UI：`ui_smoke.py` **84/0**、`ui_empty_states.py` **11/0**、`ui_overflow_check.py` 8 页 `scrollWidth == 390`（宽表格仅在 `.table-wrap` 内滚动）。
  - `ui_smoke.py` 说明：新增视频号卡片识别/凭证提示与设置页视频号 Cookie 区块断言；控制台错误过滤放宽为排除故意错误密码触发的 401、新增无 Cookie 样例触发的预期业务 400（`Bad Request`）与外部 analytics 偶发 `ERR_CONNECTION_RESET`（属测试过滤调整，非应用错误消失）。
- **本机验证（`http://127.0.0.1:8000`，新代码实例）**：`POST /api/parse/sph` 非法链接 → `400 [invalid]`；合法链接无 Cookie → `400 [auth_required] 视频号解析凭证缺失或已失效，请在设置中更新元宝 Cookie`；`/api/parse/extract` 识别 `sph/supported`；`/api/settings` 含 wechat 字段；`/api/parse/history`、`/api/settings`、`/api/dashboard` 响应带 `Cache-Control: no-store, no-cache, must-revalidate, private, max-age=0`、`Pragma: no-cache`、`Expires: 0`、`Vary: X-Auth-Token, Authorization, Cookie, ...`。
- **「最近解析过的链接」隔离问题调查结论（如实说明）**：
  - 代码走查与本地/线上接口实测：`GET /api/parse/history` 对所有角色**只返回本人 `created_by` 记录**；`/api/logs/parses`、`/api/dashboard.recent_parses`、`/api/export/parses` 普通用户按归属过滤、超管看全部。**接口层与浏览器实测均未复现跨用户泄露**。
  - 推断根因：线上 `/api/*` 响应缺少 `Cache-Control`（线上响应头当时无该字段，经 CDN 边缘节点，`eo-cache-status: MISS`、`vary: Origin, Accept-Encoding` 不含鉴权头），边缘可能按 URL 复用带用户态的 GET JSON 响应。该推断**未在线上直接抓到命中缓存的证据**，属高可信推断而非确证。
  - 已加固：全局 `NoStoreApiMiddleware` 禁缓存 + `Vary` 含鉴权头；前端按登录用户切换重置解析历史；隔离回归断言。**线上仍为旧版本（未重新发布），加固效果需重新发布后观察线上 `Cache-Control` / `eo-cache-status` 确认。**
  - 线上排查用的临时用户 `iso_a3fe75`（id=4）已通过管理员 `DELETE /api/users/4` 处理（系统为逻辑删除：用户名改为 `deleted_4_iso_a3fe75`、`is_active=false`，用户表保留该行）；其遗留的 1 条解析记录（`P-3f8ed2134793`，`https://example.com/iso-ba77c5ff25`）无删除接口，等待保留天数自动清理。线上原有用户/任务/文件未受影响。
  - **第五轮发布后线上实测（2026-12-29 晚）**：`/api/parse/env`、`/api/parse/history`、`/api/settings`、`/api/dashboard`、`/api/tasks`、`/api/files` 均返回 `Cache-Control: private, must-revalidate, no-cache, no-store, max-age=0`、`Pragma: no-cache`、`Expires: 0`、`Vary: X-Auth-Token, Authorization, Cookie, Accept-Encoding`、`eo-cache-status: MISS`；首页 bundle `assets/index-ttQ9NgHl.js`；`/api/parse/extract` 识别 `https://weixin.qq.com/sph/...` 为 `sph/supported`；`POST /api/parse/sph` 非法链接 400 `[invalid] 仅支持视频号分享链接（weixin.qq.com/sph/...），不支持域名：example.com`、合法链接（admin007 与 demo 均未配元宝 Cookie）400 `[auth_required] 视频号解析凭证缺失或已失效，请在设置中更新元宝 Cookie`；`/api/settings` 含 `has_wechat_cookie=false/wechat_cookie_masked=""/effective_wechat_cookie_source=none`，demo 改全局设置 403；线上用户仍为 3 个（admin007/demo/abc12345）、9 任务、4 文件；浏览器实测：admin007 解析页含「视频号」与 6 个最近链接 chip（含视频号）、设置页含「视频号 Cookie（腾讯元宝）」区块与 4 个 Cookie 教程；demo 解析页仅 1 个本人 chip（不含管理员视频号链接）、设置页含视频号区块与「普通用户仅可配置个人 Cookie」提示。注：本次线上测试在 admin007 名下新增了 1 条 `sph` 解析记录（`sph/abc123XYZ`）与解析提取记录，属验证产生的正常记录。
- **待用户用真实 Cookie 与真实分享链接验证的事项**：
  1. 设置页保存真实腾讯元宝（`yuanbao.tencent.com`）登录 Cookie 后，`POST /api/parse/sph` 或解析页提交真实视频号分享文案能否成功返回标题/描述/封面/作者/时长/清晰度档位（`h264` 默认优先）。
  2. 确认创建任务后，下载是否在开始时重新解析拿到最新直链并成功落盘到 `downloads/sph/`、登记文件库、产生完成通知；核对文件名 `标题[_h264|_h265].mp4` 与大小。
  3. 选择 `h265`/`default` 档位下载是否可用；Cookie 过期或失效时是否返回「视频号解析凭证缺失或已失效，请在设置中更新元宝 Cookie」。
  4. 真实分享链接的文案格式兼容性（前后文案、标点、混排其他链接）以及第三方接口是否有 IP/频控、字段变动。
  5. 重新发布后，线上 `GET /api/parse/history` 响应是否带 `Cache-Control: no-store...` 与 `Vary: X-Auth-Token...`，并用两个普通用户复核「最近解析过的链接」互不可见。（2026-12-29 第五轮已发布：响应头与 admin007/demo 隔离已在线上验证通过，见上文「第五轮发布后线上实测」。）

### 9.4.1 线上 Cookie 每次重新登录就消失的根因与修复（2026-12-29 晚，**已重新发布，第七轮**）

> 状态如实标注：本修复已在本机完成并通过测试（`test_core.py` 165/0、其余回归全部通过），**已于 2026-12-29 晚重新发布（第七轮），线上迁移已生效**：`download_root=/workspace/runtime/downloads`，任务 9 / 文件 4（`exists=true`）/ 解析记录 27 / 操作日志 108 / 登录日志 44 均完整。**需要在设置页重新保存一次抖音 Cookie 与视频号（腾讯元宝）Cookie**，此后退出/重新登录以及后续发布均不再丢失（后者待下一次发布复核）。

- **现象**：用户在线上保存抖音 Cookie / 视频号（腾讯元宝）Cookie 后，退出或重新登录（或过一会儿）设置页又显示「未配置」。
- **根因（已用线上/本地数据与发布日志交叉核对）**：
  1. 发布工具每次 `deploy` 都会把本地整个工作区（含 `data/linkhub.db` 与 `data/.secret_key`）打包上传并解压到沙箱 `/workspace`，覆盖云端同名文件；而应用此前把运行时数据库固定放在 `项目根/data/linkhub.db`（即 `/workspace/data/linkhub.db`）。**每次发布，线上数据库都被本地 3 用户/9 任务/27 条解析记录的本地库替换**——用户线上保存的 `cookies`（抖音 `douyin:1`、视频号 `wechat:1`）随旧库一起消失。
  2. 佐证：线上操作日志总数（113 = 本地 102 + 本次线上测试新增 11 条，`14:3x` 之后的新增均保留）、线上解析记录 28 条（本地 27 + 今晚线上 1 条 `sph/ADQ85uxBMl`）、登录日志存在 `14:xx` 新增但 `cookies` 设置回退到本地快照（`douyin:1`/`wechat:1` 不存在）；发布日志显示 14:32 第六轮发布 `tar -xzf site-bundle.tar.gz` 直接解压到 `/workspace`，其上 `data/` 来自本机。
  3. **不是登录逻辑清除 Cookie**：`auth.login` 只创建新会话，不触碰 `settings.cookies`；`logout` 只删当前 session；单用户 Cookie 保存在 `settings` 表 `cookies` JSON（key `douyin:<uid>`/`wechat:<uid>`，Fernet 用 `data/.secret_key` 加密）。本机/线上实测：同一份 DB 下保存 → 退出 → 重新登录 → 换新会话，`has_douyin_cookie`/`has_wechat_cookie` 均为 `true`（说明登录不会清 Cookie）。
- **修复（`backend/app/config.py`）**：
  - 新增 `resolve_runtime_dirs(base_dir, env, is_windows, workspace_dir)`：**在 Linux 沙箱且项目根为 `/workspace` 时**，把运行时 `DATA_DIR`/`DOWNLOAD_DIR` 默认放到发布包之外的 `/workspace/runtime/data`、`/workspace/runtime/downloads`；`LINKHUB_DATA_DIR`/`LINKHUB_DOWNLOAD_DIR` 优先，另支持 `LINKHUB_RUNTIME_DIR` 显式指定。Windows 本机与非 `/workspace` 目录行为不变（仍是项目内 `data/`、`downloads/`）。
  - 新增 `_migrate_legacy_runtime_data()`：云端首次启用 runtime 时**一次性**复制旧版 `/workspace/data/linkhub.db`、`.secret_key`、`logs/` 与 `/workspace/downloads/` 到 runtime（已存在的 runtime 文件不覆盖），成功后写 `runtime/.migrated`，以后发布不再触碰 runtime 数据。
  - 依赖：`settings.get_settings()` 中原有「`download_root` 路径在当前环境不存在则回退 `DOWNLOAD_DIR`」逻辑，迁移后云端自动回退到 `/workspace/runtime/downloads`。
- **测试（`tests/test_core.py` 新增 `test_runtime_dirs_and_legacy_migration`，11 项）**：Linux `/workspace` → `runtime/data`、`runtime/downloads`；Windows 与普通目录不使用 runtime；`LINKHUB_DATA_DIR`/`LINKHUB_DOWNLOAD_DIR` 优先；`LINKHUB_RUNTIME_DIR` 生效；旧 DB/密钥/日志/下载产物迁移；runtime 已有 DB 不被旧数据覆盖；`.migrated` 写入且二次启动不重复迁移。`test_core.py` **165 通过 / 0 失败**；回归 `test_sph.py` 152/0、`test_douyin.py` 117/0（离线）、`test_share_and_ticket.py` 24/0、`test_aria2_bootstrap.py` 31/0。
- **第七轮发布与线上核验（2026-12-29 晚）**：`workbuddy_sites_deploy` 成功（`verified=true`、`deployedAs=http-service`、`sandboxId=a5fd3sodvcn35qxkwvox22dne6nb3shhlyrzncqa`，分享链接不变 `https://linkhub-download.app.workbuddy.host/?sharecode=6FSIXRNIAA`）。线上 `GET /api/settings`（admin007）：`download_root=/workspace/runtime/downloads`（迁移生效、`download_root` 已回退到 runtime）、`has_bili_cookie=true`、`has_quark_cookie=true`、`has_douyin_cookie=false`、`has_wechat_cookie=false`、`effective_wechat_cookie_source=none`；`/api/parse/env` → `{"ytdlp": true, "aria2": true, "ffmpeg": true}`；`/api/tasks` 9、`/api/files` 4（`abs_path` 以 `/workspace/runtime/downloads/` 开头、`exists=true`）、`/api/logs/parses` 27、`/api/logs/ops` 108、`/api/logs/login` 44。
  - 说明：本次是首次切换到 runtime 目录，迁移源 `/workspace/data/linkhub.db` 在解压时已被发布包覆盖，因此此前 14:34 线上产生的那 1 条视频号解析记录（`sph/ADQ85uxBMl`）与 14:38–14:44 的部分操作/登录日志未能进入 runtime（属一次性迁移重置）；此后 runtime 数据不在发布包内，不再被覆盖。
  - 本窗口线上核验时曾临时保存并立即清除 admin007 的假抖音/假元宝 Cookie（每次保存前已确认线上 `has_douyin_cookie=false`/`has_wechat_cookie=false`，未覆盖任何真实 Cookie；清除后 `has_*_cookie=false`、`effective=none`，操作日志有记录）。
- **待验证**：① 用户在线上重新保存真实抖音 Cookie 与视频号（腾讯元宝）Cookie 后，退出/重新登录/等待，设置页仍显示已配置（`has_*_cookie=true`、`effective=user`）；② **下一次重新发布**后仍保留（runtime 不被覆盖，需用户再次要求发布后复核）；③ 真实元宝 Cookie 授权解析与下载（`objectDesc.media` 清晰度档位、下载落盘 `downloads/sph/`）。

### 9.5 视频号线上真实解析失败修复：HTTP 201 与匿名公开信息兜底（2026-12-29 晚，**已重新发布，第六轮**）

> 状态如实标注：本轮为线上真实使用问题（用户提交真实视频号分享链接后卡片提示 `HTTP 201` 异常）的修复；本地测试通过（`tests/test_sph.py` 152 通过 / 0 失败，其余回归套件全部通过），**已于 2026-12-29 22:33 左右重新发布（第六轮），线上首页入口已切换为 `assets/index-vG5ax4uL.js`（含 201 修复与新卡片文案）**。注：线上 `admin007`/`demo` 当前均未配置元宝 Cookie（`has_wechat_cookie=false`），因此无 Cookie 解析会返回 `[auth_required] 视频号解析凭证缺失或已失效，请在设置中更新元宝 Cookie`——这是规格要求（匿名拿不到视频直链）；**带真实元宝 Cookie 的授权解析与下载仍待用户配置后验证**。

- **根因（本机对官方接口实测确认，2026-12-29）**：
  1. `POST https://channels.weixin.qq.com/finder-preview/api/feed/get_feed_info` 正常响应是 **HTTP 201 Created**（不是 200）。旧代码以 `if r.status_code != 200: raise api_changed` 判定，真实用户即使有元宝 Cookie 也会得到 `[api_changed] 视频号预览接口返回异常状态 HTTP 201`（即截图中的失败卡片）。
  2. 作者昵称位于 `data.authorInfo.nickname`，旧代码只从 `feedInfo.contact`/`objectDesc.contact` 等字段读取，导致作者显示为 `-`；封面回退也不含 `data.coverUrl` / `authorInfo.headImgUrl`。
  3. 实测未授权/匿名模式（请求体 `{"baseReq":{"generalToken":""},"shortUri":"<id>"}`，`shortUri` 只接受纯 id，传整条 URL 或 `sph/<id>` 会返回 `{"data":{"errMsg":{"type":2,"title":"此内容暂时无法播放"}},"errCode":0}`）返回 HTTP 201，结构为 `data.authorInfo`（昵称/头像）+ `data.feedInfo`（`description`/`coverUrl`/`picInfo`/`createtime`/点赞评论数等公开基础信息），**无 `objectDesc.media`、无视频直链、无时长/宽高/大小**；图集内容仅返回 `picInfo`。
- **修复内容**：
  - `backend/app/adapters/sph.py`：新增 `_ok_status(status) -> status in (200, 201)` 并应用于 `get_parse_result` 与 `get_feed_info`；`_fetch_feed_info` 改为返回整个 `data`（含 `authorInfo`/`feedInfo`），`errMsg` 为 dict 时取 `title`；`_extract_author`/`_extract_cover` 兼容 `data.authorInfo`（`nickname`/`headImgUrl`）与 `data.coverUrl`；新增 `_extract_pic_list` 识别图集、`_desc_meta`/`_probe_detail` 统一提取元信息；`_extract_qualities` 兼容多路径直链来源并保留 `h264 → default → h265` 顺序；**`probe` 在授权响应没有视频流或 feed 返回 `api_changed`（非直链非法、非 401/403 凭证错误、非网络错误）时做匿名兜底**：仅返回公开基础信息（标题/描述/作者/封面），`qualities=[]`、`has_playable=False`、`auth_hint` 提示元宝 Cookie 失效/需更新，**绝不伪造可下载性**；有 `picInfo` 无视频流的图集返回 `unsupported`（「该视频号内容为图集（N 张图片），当前仅支持视频号视频下载」）；直链校验失败（消息以「视频直链」开头）与 401/403/网络错误不做兜底。下载阶段 `_probe_full` 不兜底，仍要求取到真实直链，失败返回明确错误。
  - `backend/app/routers/parse.py`：`parse_sph` 返回增加 `has_playable`（`qualities` 非空）；操作日志 detail 区分「解析成功（视频 N 档）」与「仅公开基础信息（未取得视频流，需更新元宝 Cookie）」。
  - `frontend/src/views/ParseView.vue`：视频号卡片在 `qualities` 为空时显示 warning 提示（`auth_hint` 或默认文案）而非空清晰度组；徽章区分「视频号 · 公开分享视频」与「视频号 · 仅公开基础信息」；`footHint` 提示需更新元宝 Cookie；`canCreate` 仍要求至少一档清晰度，**不提供下载入口**。
  - `tests/test_sph.py`：`_handler_factory` 中 feed 默认返回 **201**（保留 200 兼容用例）；新增 `test_feed_201_author_album_and_fallback`（A–G：201 + `data.authorInfo` 作者/封面回退 + 档位/时长；200 兼容；图集 `unsupported`；feed 502 → 匿名兜底 `qualities=[]`/`has_playable=False`；feed 403 → `auth_required` 且不兜底；直链 localhost → `api_changed` 且不兜底；授权响应无 media 无 picInfo → 匿名兜底）。
  - 前端已 `npm run build` 并清空重建 `web/`（新入口 `assets/index-vG5ax4uL.js`，`web/assets` 23 个文件，与 `frontend/dist` 逐文件一致）。
- **本地测试结果（2026-12-29 晚）**：`tests/test_sph.py` **152 通过 / 0 失败**；回归 `test_core.py` **154/0**、`test_douyin.py` **117/0**（`LINKHUB_SKIP_NET=1` 离线）、`test_share_and_ticket.py` **24/0**、`test_aria2_bootstrap.py` **31/0**。本机 8000 冒烟（新构建）：首页入口 `assets/index-vG5ax4uL.js`、静态资源 200；`POST /api/parse/sph` 非法域名 `400 [invalid] 仅支持视频号分享链接（weixin.qq.com/sph/...），不支持域名：example.com`、无元宝 Cookie `400 [auth_required] 视频号解析凭证缺失或已失效，请在设置中更新元宝 Cookie`；`POST /api/parse/extract` 识别 `sph/supported`；demo 浏览器登录进入 `/parse` 无控制台错误、正常渲染。冒烟写入的测试记录已清理，本地库恢复为 3 用户 / 9 任务 / 4 文件 / 27 解析记录。
- **第六轮发布与线上核验（2026-12-29 22:33，用户明确要求「要的就是上线版本」后发布）**：`workbuddy_sites_deploy` 成功（`verified=true`、`deployedAs=http-service`、`sandboxId=a5fd3sodvcn35qxkwvox22dne6nb3shhlyrzncqa`，分享链接不变 `https://linkhub-download.app.workbuddy.host/?sharecode=6FSIXRNIAA`）；线上首页入口已为 `assets/index-vG5ax4uL.js`；`GET /api/settings`（admin007）响应头仍带 `Cache-Control: no-store, no-cache, must-revalidate, private, max-age=0`、`Pragma: no-cache`、`Expires: 0`、`Vary: X-Auth-Token, Authorization, Cookie`；`has_wechat_cookie=false`、`effective_wechat_cookie_source=none`；`POST /api/parse/sph` 对真实链接 `https://weixin.qq.com/sph/ADQ85uxBMl`（admin007 无元宝 Cookie）返回 `400 [auth_required] 视频号解析凭证缺失或已失效，请在设置中更新元宝 Cookie`（不再是旧的 `HTTP 201` 错误）、非法域名 400 `[invalid]`；`/api/parse/extract` 识别 `sph/supported`；demo `/api/parse/history` 仍仅 1 条本人记录（隔离正常）；admin007 解析历史 20 条（含本次用户提交的 `sph/ADQ85uxBMl`）。
- **已线上验证的 Cookie 路径**：admin007 保存临时假元宝 Cookie 后 `GET /api/settings` 显示 `has_wechat_cookie=true`、`wechat_cookie_masked='hy_use...test（共58字符）'`、`effective_wechat_cookie_source=user`；`POST /api/parse/sph` 仍返回 `400 [auth_required] 视频号解析凭证缺失或已失效，请在设置中更新元宝 Cookie`（说明已走授权路径且对无效元宝 Cookie 正确归类，不再出现 `HTTP 201` 异常）；随后 `DELETE /api/settings/cookie/wechat` 已清除假 Cookie（`has_wechat_cookie=false`、`effective_wechat_cookie_source=none`），操作日志已记录（未保留任何测试 Cookie）。
- **尚未完成 / 待验证**：① 线上 `admin007`/`demo` 均未配置真实元宝 Cookie，需用户在设置页保存真实腾讯元宝 Cookie 后，真实链接才能走授权解析并返回清晰度档位；② 真实元宝 Cookie 授权模式下 `data.objectDesc.media` 是否返回 `h264/default/h265` 清晰度直链、作者昵称回退与时长是否生效**尚未用真实 Cookie 验证（待验证）**；③ 匿名兜底与图集 `unsupported` 在真实链路中的分流（mock + 本机匿名实测，线上待真实 Cookie 复测）；④ 下载阶段重新解析取最新直链与落盘 `downloads/sph/` 仍未经真实 Cookie 验证（待验证）。

### 9.6 视频号「有元宝 Cookie 仍 0 档位、无法创建任务」根因与修复：exportId 误用 `wx_export_id`（2026-12-29 晚，**已重新发布，第八轮**）

> 状态如实标注：本轮为线上真实使用问题（用户截图：视频号卡片「视频号 · 公开分享视频」「清晰度（0 个可用）」「该视频未返回可下载视频流」、确认创建置灰）的修复；**已于 2026-12-29 23:3x 重新发布（第八轮，用户「所有的都直接改线上版本就行」后发布）**，并用线上已保存的真实元宝 Cookie 完成端到端核验：解析出 2 档、创建任务并下载完成落盘 `downloads/sph/`（见下「第八轮发布与线上核验」）。

- **现象与线上取证（2026-12-29 23:0x）**：
  - 线上 `GET /api/settings`（admin007）：`has_wechat_cookie=true`、`wechat_cookie_masked='_qimei...7091（共1584字符）'`、`effective_wechat_cookie_source=user`、`has_douyin_cookie=true`、`download_root=/workspace/runtime/downloads` → **元宝 Cookie 已保存且第七轮 runtime 持久化生效**（15:13:15 保存视频号 Cookie、15:11:19 保存抖音 Cookie）。
  - 线上 `POST /api/parse/sph` 对 `https://weixin.qq.com/sph/AH6u6IvXxS`、`ADQ85uxBMl` 均返回 200 但 `qualities=[]`、`has_playable=false`、`has_cookie=true`、`cookie_source=user`、`auth_hint="元宝/视频号接口返回异常（视频号预览接口未返回 feedInfo：此内容暂时无法播放），当前仅解析公开基础信息，尚未取得可下载视频流；请更新元宝 Cookie 后重试"`；操作日志为 `probe_sph success 仅公开基础信息`。前端在 `qualities=[]` 时禁用「确认创建」→ **不能建任务 → 下载不了**。同一时刻抖音解析正常（15:14:43 `解析成功（视频 2 档）`）。
- **根因（高置信；上游多份实测资料一致 + 本机匿名实测复现）**：
  - `backend/app/adapters/sph.py` 的 `_parse_result_url()` 返回了 `(wx_export_id, token, eid)`，`_fetch_feed_info()` 把 **`wx_export_id` 当作 `exportId`** 放进请求体 `{"baseReq":{"generalToken": token}, "exportId": wx_export_id}`；`eid`（来自元宝 `data.playable_url` 的查询参数）只被塞进了 Referer。**上游实测（`ltaoo/wx_channels_download` 等多家）一致确认：`get_feed_info` 的 `exportId` 必须取 `playable_url` 的 `eid`**（`generalToken` 取 `token`）；`wx_export_id` 与 `eid` 前缀相同、后半段不同，用错时的典型响应正是 **HTTP 201 + 空 feed + `data.errMsg={"type":2,"title":"此内容暂时无法播放"}`**。
  - 本机匿名实测复现：`get_feed_info {"exportId": sceneInfo.dynamicExportId}`（与错误 id 同型）→ HTTP 201 `{"data":{"errMsg":{"type":2,"title":"此内容暂时无法播放"},"sceneInfo":{...}},"errCode":0}`；而匿名 `shortUri` 模式可正常返回公开 `feedInfo`（无视频流）。原代码随后把该 msg 包成 `api_changed`，`probe()` 再走匿名兜底 → `qualities=[]` + `auth_hint` 提示「请更新元宝 Cookie」，**文案误导**（Cookie 实际有效，是请求参数错了）。
  - 次因（体验层面）：用户截图的卡片渲染（「视频号 · 公开分享视频」「清晰度（0 个可用）」「该视频未返回可下载视频流」「视频直链有时效」框）与当前线上/本地构建（`ParseView-CE5e0gSs.js`：`qualities=[]` 时显示 `auth_hint` 警告、徽章「仅公开基础信息」、不渲染清晰度组与时效提示框）不符，判断为用户浏览器缓存了旧 `index.html`/旧 chunk（`/api/*` 有 no-store，但静态 `index.html` 此前无禁缓存头）。
- **修复内容**：
  - `backend/app/adapters/sph.py`：
    1. `_parse_result_url()` 改为返回 `(eid, token, wx_export_id)`，`eid` 取 `playable_url` 查询参数；`token` 与 `eid` 各自缺失均抛 `api_changed`（不再静默让 `eid` 为空）；`wx_export_id` 仅做非空校验与记录。
    2. `_fetch_feed_info(export_id, token)` 请求体 `exportId` 使用 `eid`，Referer `_feed_headers(token, export_id)` 使用同一 `eid`；`_probe_detail` 返回 `"export_id": eid`（调度器 `meta_cb` 回填的 `opts["export_id"]` 语义随之变为正确 eid）。
    3. 空 feed 且 `data.errMsg` 含 `title`（如「此内容暂时无法播放」）→ 抛 `invalid`「该视频号内容暂不可播放（此内容暂时无法播放），可能为内容受限、已删除，或元宝 Cookie 登录账号无权查看该视频」；errMsg 无有效 title → 仍 `api_changed`；登录/凭证语义 → 仍 `auth_required`。
    4. 同步头部注释/docstring。
  - `backend/app/main.py`：SPA 入口 HTML（`/`、`/index.html`、任意前端路由回退）加 `Cache-Control: no-store, no-cache, must-revalidate, private, max-age=0`、`Pragma: no-cache`、`Expires: 0`；`/assets/*` 带哈希静态资源保持原样可缓存（避免用户继续运行旧前端）。
  - `backend/app/routers/parse.py`：`parse_sph` 响应补 `has_playable = bool(qualities)`（与操作日志/解析记录口径一致；首次发布后发现旧响应体未带该字段，补齐后再次发布）。
  - `tests/test_sph.py`：feed 请求体断言改为 `exportId == "EID456"`（即 `playable_url` 的 `eid`，不是 `wx_export_id="EXP999"`），并断言 feed 请求/Referer 不出现 `EXP999`；新增「`playable_url` 缺 `eid` → `api_changed`」「feed 201 + `data.errMsg={"type":2,"title":"此内容暂时无法播放"}` → `invalid`」「feed 201 + 空 `errMsg` 无 `feedInfo` → `api_changed`」。
- **本地测试结果（2026-12-29 23:2x）**：`tests/test_sph.py` **155 通过 / 0 失败**；回归 `tests/test_core.py` **165/0**、`tests/test_douyin.py` **117/0**（`LINKHUB_SKIP_NET=1`）、`tests/test_share_and_ticket.py` **24/0**、`tests/test_aria2_bootstrap.py` **31/0**。本机直连真实 `get_feed_info`（错误/占位 id + 空 token）确认返回 `[invalid] 该视频号内容暂不可播放（此内容暂时无法播放）…`（不影响线上）。
- **第八轮发布与线上核验（2026-12-29 23:3x，用户明确要求「所有的都直接改线上版本就行」后发布）**：`workbuddy_sites_deploy` 成功（`verified=true`、`deployedAs=http-service`、`sandboxId=a5fd3sodvcn35qxkwvox22dne6nb3shhlyrzncqa`，分享链接不变 `https://linkhub-download.app.workbuddy.host/?sharecode=6FSIXRNIAA`；因补 `has_playable` 共发布 2 次，第二次后配置/任务/文件均保留）。
  - 线上首页 `GET /?sharecode=6FSIXRNIAA`：`Cache-Control: no-store, no-cache, must-revalidate, private, max-age=0`、`Pragma: no-cache`、`Expires: 0`，入口 `assets/index-vG5ax4uL.js`（`/assets/*` 不带 no-store）。
  - `GET /api/settings`（admin007）：`has_wechat_cookie=true`、`has_douyin_cookie=true`、`effective_wechat_cookie_source=user`、`download_root=/workspace/runtime/downloads` → **Cookie 与 runtime 数据跨本次发布保留**（修复前每次发布都会丢 Cookie 的问题不再出现）。
  - `POST /api/parse/sph`（admin007，真实元宝 Cookie）对 `https://weixin.qq.com/sph/AH6u6IvXxS` 与 `ADQ85uxBMl`：200 `[success]`，`title=评上院士我能适应吗#博士#吉他弹唱#天下#歌曲改编`、`uploader=请叫我仁博`、`has_cookie=true`、`cookie_source=user`、`has_playable=true`、`qualities=[h264(默认优先,best), h265]`、`auth_hint` 为空、`cover` 为 `finder.video.qq.com` 封面直链；操作日志 `probe_sph success 解析成功：…（视频 2 档）`。
  - 端到端下载：`POST /api/parse/confirm` 创建任务 `T-b78d456d59c4`（sph，`quality_id=h264`）→ 数秒内 `completed`、`progress=100`、`file_name=评上院士我能适应吗#博士#吉他弹唱#天下#歌曲改编_h264.mp4`、`total_size=2637968`；文件库 `/api/files` 登记 `source_type=sph`、`abs_path=/workspace/runtime/downloads/sph/…_h264.mp4`、`exists=true`；`/api/tasks` 共 10 条、`/api/files` 4 条（跨第二次发布保留）。
- **待验证（如实说明）**：① 真实授权响应中 **时长为 0 / 宽高为 0**（返回 `duration_str='-'`、`duration=0`、`width=0`、`height=0`）——上游实测也提示授权模式 `feedInfo` 可能不含时长/分辨率字段，卡片显示「-」属如实呈现，不伪造；② 选择 h265 档位下载未单独实测（默认 h264 已实测）；③ 其他内容类型（图集 `mediaType=2`、私密/已删除、需要特定微信账号权限的视频）在真实链路中的错误文案（`invalid`/`unsupported`）待遇到时复核；④ 用户浏览器若仍显示旧界面，需 `Ctrl+F5` 强制刷新一次（首页 HTML 已加 no-store，新访问会拿到新版本）。

### 9.7 平台共享 Cookie 四平台（B站 / 夸克 / 抖音 / 视频号）+ 逐平台共享开关（2026-12-29，**本地已实现并测试通过；待发布/待线上验证**）

> 状态如实标注：本轮为用户需求「平台共享 Cookie，b站，夸克，抖音，视频号四个 cookie，管理员可以选择是否共享给全部用户，普通用户不配置自己的 cookie 的话，默认使用管理员共享的 cookie」。**代码与本地测试已完成（2026-12-29 晚），尚未重新发布到线上**；用户最新消息未明确要求发布（上一轮「所有的都直接改线上版本就行」的同意不跨轮沿用），需用户确认后再发布。

- **原缺口**：
  1. 平台共享仅有**一个总开关** `share_platform_cookies`，管理员无法「只共享某几个平台、关闭另一个平台」；
  2. `cookie_store.SHARED_KEYS` 只有 `bili:shared`/`quark:shared`/`douyin:shared`，**缺 `wechat:shared`**（视频号共享 Cookie 无处存放）；
  3. `SettingsUpdateReq` 无 `wechat_cookie_shared`，无法通过设置接口保存视频号共享 Cookie；
  4. 设置页平台共享卡片只支持 B站/夸克/抖音，**没有视频号**；
  5. 普通用户无权修改共享 Cookie 的 403 校验未覆盖 `wechat_cookie_shared` / 平台开关 / 清除共享。
- **实现（增量改动，未改数据库表结构、未引入新依赖）**：
  - `backend/app/cookie_store.py`：`COOKIE_KINDS=("bili","quark","douyin","wechat")`，`SHARED_KEYS` 由 `COOKIE_KINDS` 生成（含 `wechat:shared`）；共享开关存储结构升级为 `{"enabled": bool, "kinds": {"bili": bool, ...}}`（向后兼容旧的 `{"enabled": true}`：`kinds` 缺省视为与该平台跟随总开关）；`is_shared_enabled(kind=None)`：总开关关 → False，`kind` 指定时返回「总开关开 且 该平台未单独关闭」；`set_shared_enabled(flag, kind=None)`：切总开关时清空 `kinds`（恢复全部跟随总开关）、单独改平台只动该平台（`kinds[kind]=flag`，总开关缺省/未开时为 True 写入）；`resolve_cookie(kind, user)`：**个人 Cookie 优先 → (`plain`, `"user"`)**；否则共享 Cookie 可解密且（请求者是 `super_admin` 或（总开关开 且 该平台开关开））→ (`plain`, `"shared"`)；否则 (`None`, `"none"`)；`resolve_cookie_for_user_id`（调度器线程按任务创建者）复用同一规则 → **解析与下载均自动回落共享**；`get_platform_cookie_enc` / `set_platform_cookie` / `clear_platform_cookie` / `platform_cookie_status` 校验 `kind`、仅存 Fernet 密文。
  - `backend/app/schemas.py`：`SettingsUpdateReq` 新增 `wechat_cookie_shared: str | None`、`share_cookie_kinds: dict[str, bool] | None`、`clear_cookie_shared: list[str] | None`（保留 `share_platform_cookies` 与 `bili/quark/douyin_cookie_shared`）。
  - `backend/app/routers/settings.py`：
    - `GET /api/settings`：新增 `share_cookie_kinds`（四平台当前是否对普通用户共享，总开关关时全部 False）、`wechat_cookie_shared_masked`、`has_wechat_cookie_shared`；保留 `share_platform_cookies`、四平台 `has_*_cookie_shared` / `*_cookie_shared_masked`、`effective_*_cookie_source`；**任何共享 Cookie 明文都不下发**。
    - `PUT /api/settings`：`shared_keys` 含 `wechat_cookie_shared`、`share_cookie_kinds`、`clear_cookie_shared`，任一出现且非超管 → **403「仅超级管理员可配置平台共享 Cookie」**；超管保存时依次写四个平台共享密文（空串不写）→ 显式 `share_platform_cookies` 设总开关 → `share_cookie_kinds` 逐平台 `set_shared_enabled(bool(v), kind=k)`；**未显式传总开关、任一平台为 True 且当前总开关未开 → 自动开启总开关**（避免「勾了平台却不生效」）；`clear_cookie_shared` 逐个 `clear_platform_cookie`；操作日志用中文平台名，不含明文。
  - 四个解析端点（`parse_bilibili` / `parse_douyin` / `parse_sph` / `parse_quark`）已在用 `resolve_cookie(kind, user)` 并回填 `has_cookie`/`cookie_source`，调度器按任务创建者 `resolve_cookie` / `resolve_cookie_for_user_id` —— 共享回落对**解析与下载**同时生效，无需改调度器。
  - `frontend/src/views/SettingsView.vue`：平台共享卡片改为 `SHARED_KINDS` 四平台（📺 B站 / ☁️ 夸克 / 🎵 抖音 / 📹 视频号）v-for 卡片：每平台「已配置/未配置」徽章、**「共享给全部用户（普通用户未配置个人 Cookie 时默认使用）」复选框**（无共享 Cookie 时禁用）、脱敏值、共享 Cookie textarea、保存共享 / 清除共享按钮；顶部总开关 + 四平台状态徽章（未配置/共享中/不共享）+ 当前用户四平台有效来源与规则说明；`saveShared(kind)` / `toggleShareKind(kind, checked)` 在总开关未开时自动附带 `share_platform_cookies: true`，未开该平台时附 `share_cookie_kinds {kind:true}`；`clearShared(kind)` 二次确认后发 `clear_cookie_shared`；普通用户只读提示；Cookie 设置说明文案补充视频号与共享回落规则。
  - `frontend/src/views/ParseView.vue`：`cookie_source === 'shared'` 时徽章/提示显示「已使用平台共享 Cookie / 已使用平台共享元宝 Cookie /（平台共享）」，避免用户误以为配置了个人 Cookie。
- **本地测试结果（2026-12-29，`LINKHUB_SKIP_NET=1`，`.venv/Scripts/python.exe`）**：
  - `tests/test_share_and_ticket.py` **57 通过 / 0 失败**（原 24 + 新增 33：四平台共享保存、逐平台开关`share_cookie_kinds`、自动开总开关、总开关关闭/恢复、清除单平台共享、普通用户 403 × 5、脱敏不泄明文、未知平台名忽略、个人 Cookie 优先）。
  - `tests/test_douyin.py` **127 通过 / 0 失败**（原 117 + 新增：`wechat:shared` 在 `SHARED_KEYS`、`is_shared_enabled` 总开关/平台开关语义、总开关清空 `kinds`、逐平台关闭/恢复、超管不受平台开关影响）。
  - `tests/test_sph.py` **172 通过 / 0 失败**（原 155 + 新增 17：超管保存视频号共享并开启 → 普通用户 `effective_wechat_cookie_source=shared`；u2 通过共享 Cookie 解析 `/api/parse/sph` 成功且 `cookie_source=shared`、适配器收到解密后的共享 Cookie；个人 Cookie 优先；单独关闭视频号共享后 u2 解析 400 `[auth_required]`、超管本人仍可解析；重新开启恢复；普通用户写共享/开关/清除 → 403；清除后 `has_wechat_cookie_shared=False`）。
  - `tests/test_core.py` **165 通过 / 0 失败**、`tests/test_aria2_bootstrap.py` **31 通过 / 0 失败**。
  - 前端 `npm run build` 成功，`web/` 清空重建（`web/assets` 23 文件，入口 `assets/index-t47SSxNw.js`、`SettingsView-BrYfHWX0.js`、`ParseView-DKBTgFpv.js`）。
  - 本机冒烟（临时实例 + Playwright Chrome headless，admin007）：`GET /api/settings` 含 `share_cookie_kinds` / `has_wechat_cookie_shared` / `wechat_cookie_shared_masked` / 四平台 `effective_*_cookie_source`；`PUT` 保存四平台共享 + `share_cookie_kinds {"douyin": false}` 后总开关自动为 True、四平台 `has_*_cookie_shared=true`、抖音 `不共享` 其余 `共享中`、响应不含明文；设置页渲染 4 张共享卡片（B站/夸克/抖音/视频号）、5 个复选框（总开关 + 4 平台）、状态徽章正确；普通用户 `effective_*` 为 `shared` 回落、个人 Cookie 优先 `user`。
- **待验证（如实说明）**：① **尚未发布到线上**——线上目前仍是第八轮版本（`index-vG5ax4uL.js`），无 `wechat_cookie_shared` / `share_cookie_kinds` / `clear_cookie_shared` 字段，设置页无视频号共享卡片；② 线上管理员目前只有个人 Cookie（`bili/quark/douyin/wechat`），**没有配置任何平台共享 Cookie**，需重新发布后由管理员在「设置 → 平台共享 Cookie」分别粘贴四个平台的共享 Cookie 并勾选「共享给全部用户」；③ 真实共享 Cookie 的跨用户解析/下载（尤其视频号共享元宝 Cookie、抖音共享 Cookie 的真实链路）待线上用普通用户账号实测；④ 共享 Cookie 过期/失效时的错误提示沿用各平台原有文案（不伪造成功）。

#### 9.7.1 管理员个人 Cookie 一键复制为平台共享 + 第九轮发布与线上生效（2026-12-30 凌晨）

- **用户要求**：发布线上后补充「共享cookie你帮我填上原本管理员的个人cookie」。
- **实现**：`PUT /api/settings` 新增 `mirror_admin_cookie_to_shared: true | ["bili","wechat"]`（仅超管；计入 `shared_keys`，普通用户 → 403）：服务端读取当前超管自己的个人 Cookie 密文 → `decrypt_secret` → `encrypt_secret` 写入 `cookies[f"{kind}:shared"]`；未配置个人 Cookie 的平台**保持未配置**；复制成功后自动开总开关、对应平台 `share_cookie_kinds=true`、未复制的平台明确置 `false`（避免「未配置却显示共享中」）；若调用方显式传 `share_cookie_kinds {kind:false}` 则尊重该平台不共享；明文全程不出服务端（接口只返回脱敏值）；日志只记中文平台名。前端设置页新增按钮「一键把管理员的个人 Cookie 复制为平台共享」（二次确认后调用，自动刷新状态）。
- **测试**：`tests/test_share_and_ticket.py` **69 通过 / 0 失败**（新增 12：复制四平台仅写入已配置个人 Cookie 的平台、未配置平台保持未配置、自动开总开关与逐平台开关、脱敏不含个人明文、普通用户 `wechat` 回落 `shared`、仅镜像指定平台并显式关闭、普通用户调用镜像 403）；回归 `test_sph.py` **172/0**、`test_douyin.py` **127/0**、`test_core.py` **165/0**、`test_aria2_bootstrap.py` **31/0**。
- **前端构建**：`npm run build` 成功，`web/` 清空重建 23 文件，入口 `assets/index-BySAmR2_.js`、`SettingsView-DsURCvqI.js`、`ParseView-bd7LzUDf.js`。
- **第九轮发布（2026-12-30 00:0x，用户明确「发布线上」）**：`workbuddy_sites_deploy` 成功（`verified=true`、`deployedAs=http-service`、同 `sandboxId`、分享链接不变 `https://linkhub-download.app.workbuddy.host/?sharecode=6FSIXRNIAA`），线上入口 `assets/index-BySAmR2_.js`。
- **线上已代为镜像并验证**（admin007）：`GET /api/settings` → 四个平台 `has_*_cookie=true`；`PUT /api/settings {"mirror_admin_cookie_to_shared": true}` → 200；此后 `has_bili/quark/douyin/wechat_cookie_shared` 全部 `true`、`share_platform_cookies=true`、`share_cookie_kinds` 四平台均 `true`；共享脱敏值分别为 `buvid3...5137 (1054字符)`、`b-user...sYnk (2187字符)`、`enter_...f5da (5624字符)`、`_qimei...7091 (1584字符)`（与管理员个人 Cookie 脱敏一致，确认为同源复制）。
- **线上普通用户 demo 实测（demo 无任何个人 Cookie：`has_*_cookie` 全为 False）**：
  - `effective_bili/quark/douyin/wechat_cookie_source` 全部 `shared`；
  - `POST /api/parse/sph`（`AH6u6IvXxS`）→ 200 `cookie_source=shared`、`title=评上院士我能适应吗#博士#吉他弹唱#天下#歌曲改编`、`qualities=2`；
  - `POST /api/parse/bilibili`（`BV1GJ411x7h7`）→ 200 `cookie_source=shared`、`qualities=4`；
  - `POST /api/parse/douyin`（真实作品 `7705342612525419786`）→ 200 `cookie_source=shared`、`qualities=3`、`title=【游戏乐子】为什么国产游戏更健康？…`；
  - `POST /api/parse/quark`（真实分享 `a9a5bc5c563f`）→ 200 `cookie_source=shared`、`cookie_logged_in=True`、`file_count=1`；
  - 全程未向普通用户下发任何共享 Cookie 明文（设置接口仅脱敏片段）。
- **待验证（如实）**：① 普通用户用共享 Cookie **创建任务并下载落盘**未在线上逐平台实测（解析链路已实测通过；下载走调度器同一 `resolve_cookie`/`resolve_cookie_for_user_id`，本地单测覆盖该解析函数）；② 共享 Cookie 与管理员个人 Cookie 同源，**过期时间一致**，Cookie 过期后需管理员重新在设置页保存个人 Cookie 并再次点击「一键复制」，或分别手工保存共享 Cookie；③ 共享 Cookie 被平台风控/退出登录时，普通用户会看到该平台原有错误文案（不伪造成功）。
