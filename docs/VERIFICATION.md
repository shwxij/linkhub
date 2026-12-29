# LinkHub 真实运行验证记录

> 记录时间：2026-12-28（本机 Windows，单机部署）
> 原则：仅记录实际执行过的命令与真实输出；未实际验证的项目统一标注「待验证」，不虚报。

---

## 1. 运行环境（实测）

| 项目 | 版本 / 路径 |
|---|---|
| 操作系统 | Windows（Git Bash / PowerShell） |
| Python | 3.13.14（`.venv`） |
| Node / npm | v22.23.4 / 10.9.9 |
| aria2c | 1.37.0（`bin/aria2c.exe`，RPC 127.0.0.1:6800，secret `linkhub-local-secret`） |
| ffmpeg / ffprobe | 9.1-essentials_build-www.gyan.dev（`bin/`） |
| yt-dlp | 2026.12.12（`.venv/Scripts/yt-dlp.exe`） |
| 浏览器（UI 测试） | Chrome 158.0.8127.109（Playwright channel=chrome，headless） |
| 后端依赖 | fastapi 0.169.1、uvicorn 0.58.0、SQLAlchemy 2.1.10、pydantic 2.14.4、passlib 1.9.6、bcrypt 5.1.0、cryptography 51.0.1、httpx 0.29.0、openpyxl 3.1.5、python-multipart 0.0.37 |
| 服务地址 | http://127.0.0.1:8000（uvicorn `--host 127.0.0.1 --port 8000 --app-dir backend`） |

启动命令（本轮多次重启均使用同一命令）：

```bash
.venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --app-dir backend >> data/logs/server.log 2>&1
```

数据库重置（干净种子）：

```bash
rm -f data/linkhub.db
PYTHONPATH=backend .venv/Scripts/python.exe -m app.db
# 输出: DB initialized at sqlite:///C%3A%5Csoftware%5CWorkBuddy%5Crenwu%5C2026-12-28-22-15-00%5Cdata%5Clinkhub.db
```

---

## 2. 自动化测试结果（最终代码状态）

| 测试脚本 | 命令 | 结果 |
|---|---|---|
| 核心单测 | `.venv/Scripts/python.exe tests/test_core.py` | **154 通过 / 0 失败**（含平台二进制解析、证书回退、`--no-continue`、无 ffmpeg 退化、夸克临时目录清理用任务创建者 Cookie 等） |
| 共享 Cookie 与下载票据 | `.venv/Scripts/python.exe tests/test_share_and_ticket.py` | **24 通过 / 0 失败**（独立临时实例：共享 Cookie 保存/脱敏/不下发明文、新用户回退、关闭开关、越权 403、个人优先、领票 401/403/200、票据绑定文件） |
| aria2 自举（Linux 云端逻辑） | `.venv/Scripts/python.exe tests/test_aria2_bootstrap.py` | **31 通过 / 0 失败**（离线夹具 `tests/fixtures/aria2/`：ar 归档解析、`data.tar.xz` 提取、ELF 头校验、`_install_from_deb`、`_install_extra_lib` 补齐 libssh2、架构映射、多镜像常量、diagnose/selftest 结构） |
| API 集成 | `.venv/Scripts/python.exe tests/test_api.py` | **139 通过 / 0 失败**（新增自助注册 §9b、普通用户隔离与个人 Cookie §9、文件管理增强 §13b、后台自动清理真实计时 §13c、任务详情 ETA/队列/每文件进度 §14；含夸克真实下载端到端 3 项断言（有效 Cookie 时）） |
| UI 冒烟（真实 Chrome） | `.venv/Scripts/python.exe tests/ui_smoke.py` | **80 通过 / 0 失败**（登录页注册页签与校验、自助注册→普通用户视图→保存 Cookie→日志隔离提示→退出、解析页剪贴板/最近链接、任务详情 ETA/队列/每文件进度/复制失败原因/重试、文件库统计/筛选/复制路径/批量删除/预览、设置页自动清理说明） |
| 空数据与交互 | `.venv/Scripts/python.exe tests/ui_empty_states.py` | **11 通过 / 0 失败** |
| 390px 窄屏溢出 | `.venv/Scripts/python.exe tests/ui_overflow_check.py` | 8 个页面 `scrollWidth == 390`；宽表格仅 `.table-wrap` 内滚动 |
| B站真实端到端 | `.venv/Scripts/python.exe tests/e2e_bilibili.py <URL> video\|audio` | 见 §3.1 / §3.2 |

### 2.1 `test_core.py` 覆盖项（摘要）

- 链接提取与分类：B站（`bilibili.com`/`b23.tv`/`m.bilibili.com`）、夸克 `pan.quark.cn`、磁力 `magnet:?xt=urn:btih:`（32/40 位 hex）、不支持域名分类为 `unknown` 并带原因、去重与尾部标点清理。
- 安全模块：密码 bcrypt 哈希与校验、Fernet 加解密、`mask_secret` 脱敏、域名白名单、内网/回环 IP 拒绝、`sanitize_filename`、`resolve_safe_path` 路径穿越拒绝。
- 任务状态机：`ALLOWED_TRANSITIONS` 合法/非法流转断言。
- B站适配器真实解析（外网）：`probe` 返回标题/清晰度/时长（输出示例：`标题: 【官方 MV】Never Gonna Give You Up - Rick Astley`、`清晰度: ['1080P', '720P', '480P', '360P']`、`时长: 03:32`）。
- 命令注入防护：`build_download_args` 使用参数数组（含空格/特殊字符 URL、Cookie 不拼 shell 字符串）。
- 夸克适配器逻辑：token 错误分类（404/41006 → `invalid`、41008 → `auth_required`、500 → `api_changed`、缺 stoken 不误判成功）；递归展开文件夹（mock 分页合并、路径前缀、`fid_token` 保留、`parent_fid` 记录、大小累加）。
- 夸克真实下载逻辑：直链域名白名单（允许 `*.quark.cn`、拒绝第三方/伪装子域/空链接）；本地文件名去重与清洗；`_stream_download`（起本地 HTTP 服务验证完整写入 `.part`、403 → `auth_required`、404 → `invalid`、失败/取消 `.part` 自动清理）；`download_share` 编排（mock 网络：正常路径临时目录清理回调 `(fid, False)`/`(fid, True)`、进度含完成态、同名同大小文件存在时跳过重复下载、转存失败向上抛 `api_changed` 且仍清理临时目录、配额不足 `quota` 且不创建临时目录、Cookie 未登录/缺失 → `auth_required`、所选文件不在分享内 → `invalid`）。

### 2.2 `test_api.py` 覆盖项（139 项，摘要）

1. 登录与权限：错误密码、禁用用户、正常登录、`/api/auth/me`、登出失效。
2. 链接提取与分类：混合文本提取计数、有效/未知分类。
3. B站真实解析：真实调用 `POST /api/parse/bilibili` 返回标题/清晰度/时长。
4. BT 磁链任务 / `.torrent` 校验：新 infohash 磁链任务创建、非 torrent 文件拒绝、超大文件拒绝、非法内容拒绝。
5. 夸克解析：失效分享返回 `400 [invalid]`；真实文件夹分享递归展开出文件且大小非 0；**夸克真实下载端到端**（管理员已配置有效 Cookie 时）：解析 → 建任务 → 调度器转存→取直链→下载 7,570 字节 zip → 任务 `completed` 且 total_size 一致 → 产物登记文件库 → 文件库下载 200 且字节一致（若同名同大小文件已在文件库则跳过，避免影响已有记录）。
6. 任务状态机/操作：BT 任务进入 `downloading` 后 pause→`paused`→resume→`queued/downloading`；夸克无效分享任务明确 `failed`（`[invalid]`）→retry→`queued/downloading`→cancel；取消 BT 任务→`cancelled`；对已完成任务 pause/resume/retry 均 400。
7. 仪表盘与数据库一致：`cards.total == tasks.total`；近 7 天趋势长度 7；来源占比非空。
8. 导出 Excel/CSV 与日志：CSV 行数 == 任务数+表头；XLSX 200 且 MIME 正确；`status=completed` 筛选导出条数 == 列表 total；解析记录列表/CSV/XLSX 筛选一致（类型、关键字、时间范围）；已删除任务不出现在导出与列表；导出动作写入操作日志（含条数摘要）。
9. 用户管理安全规则：不能禁用自己、不能删除自己、不能降级最后一个超管、新增普通用户、新用户可登录。
10. 日志筛选分页：操作日志分页、登录日志失败筛选。
11. 安全：内网 URL 被拒、非白名单域名被拒、不存在文件下载 404。
12. 通知：列表、全部标记已读、已读后未读=0。
13. 保留天数清理接口（§13）：days 越界 400、普通用户 403、清理返回 200 与操作日志；独立临时实例验证删除过期终态、保留进行中与未过期任务。
14. **普通用户数据隔离与个人 Cookie（§9，本轮新增/改写）**：普通用户访问操作日志/登录日志/解析记录 200 且仅含本人数据（操作日志条数 < 管理员总量、登录日志仅本人用户名、解析记录先经 `/api/parse/extract` 产生后仅本人可见）；`PUT /api/settings` 保存本人 B站 Cookie 200、`GET /api/settings` 脱敏（含 `...`、不含明文）、管理员 Cookie 不受影响；普通用户改全局设置 `max_concurrent` 403；保存/清除夸克 Cookie 200 且 `has_bili_cookie` 变为 False；`GET /api/parse/history` 返回 `history/links`；查看/操作他人任务 `T-seed-0001` 403；任务/文件列表仅本人；导出操作日志 CSV 仅本人行。
15. **自助注册（§9b，本轮新增）**：随机用户名注册成功自动登录且 `role=user`；重复用户名 400 含「已存在」；非法用户名 400 含「用户名」；弱密码 400 含「密码」；纯数字密码 400 含「字母和数字」；注册 token 可访问 `/api/auth/me`；访问 `/api/users` 403、`purge-expired` 403；新用户初始任务列表 `total=0`、文件列表 `total=0` 且返回 `stats`。
16. **文件管理增强（§13b，本轮新增）**：文件列表返回 `stats.by_kind/by_source`、每项含 `kind/abs_path/previewable/kind_label`、`scope_total == total`；`kind=archive` 筛选生效；`min_size=10485760` 与 `max_size=1048576` 筛选结果与全量列表条数一致；真实视频文件 `GET /api/files/{id}/preview` 返回 200、`video/` 类型、`inline` 且长度 >1000；`abs_path` 指向磁盘真实存在文件；普通用户预览他人文件 403；批量删除空 ids 400；临时插入文件记录后普通用户批量删除 `skipped=1/deleted=0`，管理员 `[id, 999999]` 批量删除 `deleted=1/skipped=1` 且磁盘文件已删除，并写入 `action=batch_delete` 操作日志。
17. **后台自动清理真实计时（§13c，本轮新增）**：独立临时实例（`LINKHUB_AUTO_PURGE_GRACE_SEC=1`、`LINKHUB_AUTO_PURGE_SEC=2`）插入 45 天前过期任务 + 文件库记录 + 磁盘文件 + 48 小时旧 `.part`，**不调用任何清理接口**，30 秒内轮询确认任务、文件库记录、磁盘文件、`.part` 均被自动删除，`op_logs.action='auto_purge_expired'` 出现，`T-seed-*` 种子任务保留，`notifications.title='自动清理完成'` ≥1。
18. **任务详情增强（§14，本轮新增）**：详情含 `eta_seconds/queue_position/queue_total/file_progress` 字段；插入 3 条 queued 任务与 1 条 downloading 任务（total 10,000,000 / done 2,000,000 / speed 1,000,000）→ `eta_seconds == 8.0`；`file_progress` 2 条且状态合法；queued 任务 `queue_position/queue_total` 为整数且 `total ≥ pos`（若被调度则接受 downloading/failed/completed）；未经下载/排队的任务对应字段为 null。

### 2.3 `ui_smoke.py` 覆盖项（80 项，摘要）

- 路径与登录：未登录跳转 `/login`；`.auth-logo h1`、用户名/密码输入框、提交按钮；错误密码页面内 `.alert-danger` 提示（非原生 alert）；正确登录进入仪表盘；管理员导航 7 项齐全；主题切换浅色/深色并记住；仪表盘统计卡片/图表渲染；窄屏汉堡菜单与侧边栏展开；退出登录页面内确认框并回到登录页；无未捕获 JS 错误（排除故意错误密码触发的 401）。
- 解析下载页：粘贴提取 3 张卡片（B站卡片含清晰度、「不支持的链接类型」提示）；「从剪贴板识别」按钮存在；解析后出现「最近解析过的链接」且 `.link-chip` ≥1。
- 任务中心：有数据行、SSE 实时推送徽标；详情含「实时速度」「预计剩余」「队列位置」、失败/取消任务显示「重试任务」、`.alert-danger` 内「复制」按钮。
- 文件库：显示「存储占用统计 / 按文件类型 / 按来源」；筛选 select ≥3 个；有「复制路径」按钮；勾选后出现「批量删除（1）」，点击弹出确认框（含「批量删除」「不可恢复」）后取消；预览弹窗出现 `video/img/audio` 元素。
- 日志页：操作日志/解析记录/导出入口与 CSV 下载；设置页：下载根目录、Cookie 脱敏与教程（`details.cookie-guide` 2 个）、清理按钮与确认框（含「清理」「不可撤销」）、说明含「后台每小时自动」「同时删除」「夸克」「.part」。
- **自助注册与普通用户视图**：登录页 `.auth-mode-tab` 2 个；切注册模式后前端用户名校验提示（`.auth-card` 内）；`ui_<hex>` 注册成功进入仪表盘；普通用户导航含「日志」「设置」不含「用户管理」；访问 `/users` 被重定向 `/dashboard`；设置页提示「普通用户仅可配置个人 Cookie」且下载根目录 input 为 disabled；真实保存 B站 Cookie 出现 toast「Cookie 已加密保存」并显示「已配置」；日志页显示「仅显示本人的日志」；解析页可访问；退出。

截图与结果 JSON 位于 `data/logs/ui/`：
- `ui_result.json`、`ui_empty_result.json`
- `01_login_light.png`、`02_login_error.png`、`03_dashboard_light.png`、`04_dashboard_dark.png`、`05_parse.png`、`05_tasks.png`、`05_files.png`、`05_logs.png`、`05_logs_parses.png`、`05_settings.png`、`05_users.png`、`05_profile.png`、`06_parse_cards.png`、`07_tasks_light.png`、`08_mobile_dashboard.png`、`09_mobile_sidebar.png`、`10_logout_confirm.png`、`11_dashboard_empty.png`、`12_tasks_empty.png`、`13_tasks_dark.png`

### 2.4 `ui_empty_states.py` 覆盖项（11 项，摘要）

拦截接口返回空数据后：仪表盘「暂无数据」出现 ≥4 处且成功率卡片显示「成功率 暂无数据」；任务中心/文件库/日志空状态提示；任务中心按「已完成」筛选出 2 行种子数据；搜索无结果显示空状态；任务中心导出 CSV 触发浏览器下载（`linkhub_tasks_<时间>.csv`）；操作后页面内 toast；设置页并发数越界被页面内校验拦截（「最大并发数需在 1-10 之间」）；设置合法值保存成功并 toast「下载设置已保存」。

### 2.5 `ui_overflow_check.py` 结果（390px 视口）

```
/dashboard {"vw": 390, "sw": 390, "bad": []}
/parse     {"vw": 390, "sw": 390, "bad": []}
/tasks     {"vw": 390, "sw": 390, "bad": [{"tag": "TABLE", "cls": "table", "right": 845, "width": 813}]}
/files     {"vw": 390, "sw": 390, "bad": [{"tag": "TABLE", "cls": "table", "right": 652, "width": 620}]}
/logs      {"vw": 390, "sw": 390, "bad": [{"tag": "TABLE", "cls": "table", "right": 827, "width": 795}]}
/settings  {"vw": 390, "sw": 390, "bad": []}
/users     {"vw": 390, "sw": 390, "bad": [{"tag": "TABLE", "cls": "table", "right": 652, "width": 620}]}
/profile   {"vw": 390, "sw": 390, "bad": []}
```

说明：`bad` 中列出的宽表格均位于 `.table-wrap`（`overflow-x: auto`）内部滚动，页面级 `scrollWidth` 仍等于 390，无页面级横向滚动条。

---

## 3. 真实端到端验证（联网下载）

### 3.1 B站真实「仅音频」下载（`tests/e2e_bilibili.py <BV> audio`）

- 解析：`POST /api/parse/bilibili` 返回标题、时长 03:32、清晰度 `['1080P','720P','480P','360P']`。
- 建任务：`POST /api/parse/confirm`（`options.audio_only=true`）返回 created 1 条。
- 执行：yt-dlp 下载 m4a → ffmpeg 转 MP3，进度 0→100%，状态 `completed`。
- 产物：`downloads/bilibili/【官方 MV】Never Gonna Give You Up - Rick Astley.mp3`，大小 **3,728,885 bytes**（约 8 秒完成）。
- 文件库登记：`bilibili/【官方 MV】...mp3`；仪表盘 `cards.total == tasks.total`（当次实测 15）。
- 结论：真实下载成功。

### 3.2 B站真实视频下载（`tests/e2e_bilibili.py <BV> video`，修复后复测）

- 选择 1080P（`quality_id=30080`，真实 format_id 而非旧测试中无效的 80）。
- 执行：视频流 f30080 从 0 下载至 99.7%，ffmpeg 合并音视频。
- 产物：合并后 mp4，大小 **75,234,072 bytes**，状态 `completed`（约 26 秒）。
- 文件库登记：`bilibili/...mp4`；仪表盘 `cards.total == tasks.total`（当次实测 11）。
- 结论：真实下载与 ffmpeg 合并成功。

### 3.3 BT 磁链真实下载（Big Buck Bunny，aria2）

- 磁链任务创建后由 aria2 两阶段获取元数据（`bt-metadata-only` + `bt-save-metadata`）→ 读取真实文件列表（3 个文件：`Big Buck Bunny.en.srt` 140 B、`Big Buck Bunny.mp4` 276,134,947 B、`Big Buck Bunny.jpg` 310,380 B）。
- 执行：进度持续增长；任务最终 `completed`，文件库登记 3 个文件，其中 mp4 大小 **276,134,947 bytes**。
- 通知：任务完成写入站内 `success` 通知。
- 结论：真实 BT 下载成功。

### 3.4 `.torrent` 上传解析

- `POST /api/parse/bt/torrent`（multipart 上传 `big_buck_bunny.torrent`）返回 200：
  `{name: "Big Buck Bunny", total_size: 276445467, files: [{name: "Big Buck Bunny.en.srt", size: 140}, {name: "Big Buck Bunny.mp4", size: 276134947}, {name: "Big Buck Bunny.jpg", size: 310380}]}`
- 校验：非 `.torrent` 后缀拒绝、>20MB 拒绝、非法 bencode 拒绝（见 `test_api.py` 第 4 节）。

### 3.5 重启恢复（真实杀进程后重启）

**案例 A（修复前，验证机制可行）**

- 任务 `T-2731f38a3727`（Big Buck Bunny 磁链）进度 11% 时终止后端进程（保留 aria2 驻留，DB 中 status 仍为 `downloading`）。
- 重启后端：调度器按 `aria2_gid`/infoHash 接管 aria2 中任务，进度从 25.9% 续传至 `completed`。
- 结果：文件 **276,134,947 bytes**，文件库 3 文件（srt/mp4/poster.jpg），通知含 success。

**案例 B（修复后复测）**

- 任务 `T-0dd8744d5aa6` 进度 8.4% 时终止 uvicorn（DB status 保持 `downloading`，记录进度 16.1%）。
- 重启后端：接管后从 23.4% 续传至 `completed`，文件 **276,134,947 bytes**，3 文件。
- 仪表盘：`{total: 12, downloading: 0, completed: 4, failed: 2, active: 0, usage: 494285875.0}`；文件库 total=6、usage 一致。

结论：重启前「下载中」任务可被正确接管续传并完成。

---

## 4. 关键行为验证（取消清理 / 并发 / 通知 / 导出 / 约束）

### 4.1 B站下载中取消清理（修复后复测）

- 场景：B站视频任务下载中（progress 6.0%，`downloads/bilibili/` 存在分片文件 `【官方 MV】...f30080.mp4` 4,193,280 bytes）。
- 调用取消：返回「已取消，清理 1 个临时文件」；随后 `downloads/bilibili/` 为空。
- 修复前现象：取消后残留该分片文件且提示「清理 0 个临时文件」。

### 4.2 BT 任务取消清理

- 场景：BT 任务 progress 2.1% 时取消，返回「已取消，清理 5 个临时文件」；`downloads/bt/` 为空（`[]`）。
- 已知小残留：`downloads/.metadata/` 仍保留该任务的 `.torrent`/`.aria2` 缓存（任务级清理范围不含 `.metadata`，见 README 已知限制 6）。

### 4.3 并发与任务实例（`run_id`）修复验证

- 问题现象：BT 任务 pause→resume 后，旧的监控线程句柄 `alive` 仍为 True，占用并发名额，导致新任务（如夸克）长时间 `queued`（实测等待 20 秒未调度）。
- 修复：`_start_task` 每次生成 `run_id`；`_invalidate_run` 在 pause/cancel 时立即置 `alive=False`、`run_id=None`；监控线程发现 `run_id` 不匹配即退出；`finally` 仅当 `run_id` 相同才清理 `alive`。
- 复测：pause→resume 后新夸克任务在 **1.9 秒**内进入 `failed`（说明并发名额已释放、调度正常）。

### 4.4 磁盘不足站内通知

- 构造选项 `options.total_size = 10**16`（10 PB）调用 `POST /api/parse/confirm`。
- 返回 `skipped: [{reason: "磁盘空间不足：剩余 166.7GB，需要 8.9PB"}]`，`created` 为空；通知列表新增 `warning`「磁盘空间不足 | 无法创建任务：...」。
- 修复前：仅 skipped，无站内通知。

### 4.5 导出真实校验

- `GET /api/export/tasks?fmt=xlsx&status=completed` 用 openpyxl 读取：数据行 3 == `/api/tasks?status=completed` 的 total 3。
- 表头：`['任务号','类型','标题','文件名','大小(字节)','已下载(字节)','进度%','速度(B/s)','状态','创建人','创建时间','完成时间','错误信息','原始链接']`。
- 解析记录导出：`/api/logs/parses` 列表与 `/api/export/parses`（xlsx/csv，含 `source_type`/`q`/`start`/`end` 筛选）条数一致；导出动作写入操作日志，摘要形如「导出 N 条，筛选：{...}」。
- 界面：日志页「解析记录」页签点击「导出 CSV」触发真实浏览器下载 `linkhub_parses_<时间>.csv`，并出现「导出成功，已写入操作日志」toast。

### 4.6 权限与安全拒绝（实测）

- 普通用户（`testuser1` / `demo`）访问 `/api/users`、`/api/logs/ops`、`/api/logs/parses` 均 403；导出解析记录仅返回本人数据。
- 不能禁用自己 / 删除自己 / 降级最后一个超管（均 400，带明确中文提示）。
- 非白名单域名 `https://evil.com/video` → 400；内网地址 `http://127.0.0.1:8000/api/health` → 400。
- 路径穿越：`resolve_safe_path` 拒绝 `..` 越界；不存在文件下载 404。
- 日志：仅只读接口（无 DELETE/PUT），`require_admin` 保护。
- 密码：数据库仅存 bcrypt 哈希；Cookie：Fernet 加密存储，界面与日志脱敏（如 `abcd****wxyz` 形式）。

### 4.7 仪表盘一致性（实测）

- 干净种子：`/api/dashboard` cards `{total: 4, downloading: 0, completed: 2, failed: 1, active: 0, usage: 142606336.0, disk_free: 179031896064}`；`/api/tasks` total=4；`/api/files` total=2。
- 多轮真实下载后：`cards.total == tasks.total`、`files.usage == cards.usage`（如 494285875.0 一致）。

### 4.8 种子与默认值

- 干净库：tasks=4（T-seed-0001 completed、T-seed-0002 failed、T-seed-0003 completed、T-seed-0004 cancelled）、files=2（示例视频.mp4 / 示例文档.pdf，`exists=false`）、op_logs=6、login_logs=3、notifications=2、parse_records=2。
- `/api/parse/env` → `{ytdlp: true, aria2: true, ffmpeg: true}`。
- `/api/settings` 默认值：`max_concurrent=2`、`speed_limit_per_task=0`、`retention_days=30`、`download_root=<项目>/downloads`。

---

## 5. 已修复的真实缺陷（本轮验证过程中发现）

| # | 缺陷 | 根因 | 修复 | 复测 |
|---|---|---|---|---|
| 1 | B站下载中取消后残留分片文件 | 旧清理仅匹配 `.part/.ytdl/.temp/.m4a/.webm`，不匹配 yt-dlp 分片 `*.f30080.mp4` | `_monitor_ytdlp` 记录 `[download] Destination:` 到句柄 `files`；`cancel_task` 精确清理 `root/bilibili` 内 tracked 文件 + `.part/.ytdl/.temp` + 兜底正则 + 空目录清理 | 通过（清理 1 文件，目录为空） |
| 2 | BT 任务偶发「任务被 aria2 移除」失败 | aria2 中存在同 infoHash 的 stopped `removed` 残留时，`find_gid_by_infohash` 返回该残留 gid，被误当作重启接管 | `find_gid_by_infohash` 与 `_run_task` 接管均仅接受 `active/waiting/paused/complete` | 通过（存在 2 条残留 stopped 时新建任务正常下载） |
| 3 | BT pause→resume 后并发名额被旧监控线程占用，后续任务长时间排队 | 旧句柄 `alive` 仍为 True，调度计数误判满额 | `run_id` 执行实例令牌机制；pause/cancel 立即 `_invalidate_run` 释放名额；`finally` 仅清理同 `run_id` | 通过（新任务 1.9s 内被调度，`test_api` 61/61 ×2） |
| 4 | 磁盘不足仅跳过、无站内通知 | `parse.py confirm` 未写 `Notification` | 增加 `Notification(level="warning", title="磁盘空间不足")` | 通过（通知生成、0 任务创建） |
| 5 | 前端日志页缺少「解析记录」列表与导出入口（需求 6 要求解析记录可导出） | `LogsView.vue` 仅操作日志/登录日志两页签 | 后端新增只读 `GET /api/logs/parses`；`/api/export/parses` 支持 `q/start/end` 与列表一致；前端新增「解析记录」页签、筛选、详情弹窗与导出菜单；`test_api.py`/`ui_smoke.py` 补测；重建 `frontend/dist` | 通过（`test_api` 72/72、`ui_smoke` 51/51，含真实浏览器 CSV 下载） |
| 6 | 自动化测试不可重复执行（磁链重复 / 种子状态耦合） | 测试使用固定 infohash；用例依赖 `T-seed-0004` 状态 | 改用 `secrets.token_hex(20)` 唯一 infohash；用例改为自建任务或对已完成种子断言 400 | 通过（连续两次 71/71） |
| 7 | 中文标题 B 站任务完成后文件库缺失（用户实测反馈） | Windows 下 `yt-dlp.exe` 冻结程序以 GBK 写 stdout；调度器以 `text=True, encoding="utf-8"` 读取，`[Merger] Merging formats into "…mp4"` 行中的中文被错误解码为乱码 → 产物路径无效 → `_register_files` 跳过登记，任务记录 file_name 也变成乱码 | ① `adapters/bilibili.py` 新增 `subprocess_env()`（`PYTHONIOENCODING=utf-8`、`PYTHONUTF8=1`）与 `decode_output()`（UTF-8→系统首选编码→GBK/GB18030 容错）；② 调度器 Popen 改为二进制管道 + 编码环境，`_monitor_ytdlp` 逐行 `decode_output()`；③ `_register_files` 的 `add_file` 返回是否命中，精确产物全部失效时回退按时间窗扫描；④ 启动自愈 `_self_heal_bilibili_files()` 按标题匹配补登记历史遗留产物 | 通过：真实中文标题视频 `BV1uv411q7Mv` 完整链路 360P 合并 21,863,452 bytes → 文件库出现且 exists=true；历史任务 `T-6385e9d3e726` 重启后自动补登记（5,826,477 bytes） |
| 8 | 文件库下载接口 500（浏览器点击「下载」失败） | Starlette 1.11.2 移除了 `FileResponse(..., as_attachment=True)` 参数（仅保留 `content_disposition_type`） | `routers/files.py` 改为 `content_disposition_type="attachment"` | 通过：`GET /api/files/{id}/download` 200、`video/mp4`、`Content-Disposition: attachment`、真实 5,826,477 bytes 且 `ftyp` 魔数正确；`test_api` 新增「文件库真实文件可下载(200 附件)」断言 |
| 9 | 夸克分享链接解析成功但只显示 1 个不可勾选的「文件夹」、总大小 0 B，无法创建任务（用户 2026-12-29 截图反馈） | 分享根目录为单个文件夹（如 `Ascend to ZERO`），旧 `probe` 仅列根目录且未递归；文件夹 `size=0` 且前端禁用勾选 → 卡片不可选 | `adapters/quark.py` 重写：递归展开文件夹（深度 ≤6、单目录 ≤20 页、总计 ≤1000 文件，返回 `folder_count`/`truncated`/`share_title`/`files[].path`/`files[].fid_token`）；前端夸克卡片展示相对路径与「来自 N 个文件夹」、可勾选真实文件；任务 options 记录 `file_names`/`share_title` 与实际选中大小 | 通过：真实分享 `https://pan.quark.cn/s/52e80d3ff1bd` 解析为 1 个文件 `Ascend to ZERO/Ascend to ZERO.rar`，2,254,388,611 字节（2.1 GB），默认全选、确认创建按钮可用；浏览器截图 `data/logs/ui/06_quark_card.png` |
| 10 | 夸克失效分享被误报为「接口变化」；无法判断已保存的 Cookie 是否仍有效 | token 接口对失效分享返回 HTTP 404 + `{"status":404,"code":41006,"message":"分享不存在"}`，旧代码仅在 HTTP 200 时解析 JSON，把 404 一律归为 `api_changed`；且未探测 Cookie 登录态 | 新增 `classify_token_response()`/`_classify_list_error()`：404/41006 → `invalid`、41008/401/403 → `auth_required`、其余异常 → `api_changed`；新增 `check_cookie_logged_in()`（调 `member` 接口，返回 True/False/None），解析结果附 `cookie_logged_in`，前端提示「Cookie 已失效（未登录态）」；调度器夸克分支区分「未配置 Cookie / Cookie 非登录态 / 接口不支持」三种失败原因 | 通过：`/s/abcdef123` 返回 `400 [invalid] 分享不存在或已失效：分享不存在`；真实分享带当前 Cookie 返回 `cookie_logged_in=false`；`test_core` 55/55、`test_api` 73/73 ×2 |

---

## 6. 未验证 / 待验证项（如实标注）

| 项目 | 状态 | 说明 |
|---|---|---|
| 夸克真实文件下载 | **已验证（小文件）/ 部分待验证** | 2026-12-29 复测：有效登录态 Cookie 下，**转存 → 取直链 → 带 Cookie 流式下载 → 清理**全链路实测成功：`/s/a9a5bc5c563f` 的 `Super Laura Up.zip`（7,570 字节，zip `PK\x03\x04`）端到端下载完成并登记文件库；嵌套文件夹分享 `/s/52e80d3ff1bd` 的 `Ascend to ZERO/Ascend to ZERO.rar`（2.1 GB）**转存成功并已清理**（未做 2.1 GB 长时间下载）；暂停→继续→完成、取消清理本地文件与网盘临时目录均验证（见 §8.6）。**待验证**：超大文件长时间下载与断点续传（当前暂停/继续为重新下载）、夸克删除的转存文件是否进回收站、接口风控/验证码场景。 |
| B站 Cookie 登录态下载（1080P 高码率 / 大会员内容） | **待验证** | 仅实测未登录状态下的 1080P 可用流与 720P/480P/360P 探测；Cookie 保存/脱敏/清除已实现并经单测与接口验证，但真实登录态下载未执行。系统不绕过 DRM/会员。 |
| B站字幕下载（`subtitle_lang`） | **待验证** | 参数已透传 yt-dlp（`--write-subs --sub-langs`），探测返回 `subtitles` 列表，但未在带字幕视频上完成真实下载验证。 |
| b23.tv 短链真实跳转解析 | **待验证** | 代码经 yt-dlp 直接处理短链（yt-dlp 原生跟随跳转），域名白名单包含 `b23.tv`；未用真实短链做端到端下载验证。 |
| qBittorrent WebUI 适配 | **未实现** | 需求为「aria2 或 qBittorrent」二选一，本项目实现 aria2 JSON-RPC。 |
| `retention_days` 自动清理 | **已实现并真实验证（后台定时 + 手动触发）** | 见 §8.7 与 §8.8：后台调度线程默认每 3600 秒（`LINKHUB_AUTO_PURGE_SEC`）自动执行，启动后延迟 8 秒（`LINKHUB_AUTO_PURGE_GRACE_SEC`）先巡检一次；清理过期终态任务并删除其文件库记录与磁盘文件、夸克遗留临时转存目录、>24h 的 `.part/.ytdl/.temp`、陈旧 `.torrent`/解析记录/会话。**临时实例真实计时验证**（`GRACE=1`、`INTERVAL=2`，不调用任何接口）30 秒内自动删除全部过期产物并写 `auto_purge_expired` 日志与通知。待验证/限制：多实例部署下各进程独立巡检（无分布式锁）、操作日志/登录日志不清理、`downloads/.aria2/session.txt` 不自动裁剪。 |
| 多用户隔离 | **已实现并验证（API + UI）** | 任务/文件/解析记录/操作日志/登录日志/导出/通知/SSE 按 `created_by` 或 `user_id` 隔离；普通用户越权查看/操作他人任务与文件返回 403；普通用户可保存本人 Cookie 且仅本人任务使用；管理端全量可见。**未验证**：两个普通用户并发同时操作下的隔离（单线程测试覆盖了各自隔离，未做并发压测）。 |
| 局域网多机访问 | **待验证** | 默认仅监听 127.0.0.1；如需局域网访问需改 `--host 0.0.0.0`，未做多客户端并发验证。 |
| 数据库高并发写入 | **待验证** | SQLite 默认单机场景，未做压力测试。 |
| 长时下载稳定性（小时级） | **待验证** | 端到端验证任务时长均在分钟级（B站视频约 26s，BT 约数分钟）。 |

---

## 7. 复现验证步骤（简明）

```bash
# 1) 重置干净种子并启动
rm -f data/linkhub.db
PYTHONPATH=backend .venv/Scripts/python.exe -m app.db
.venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --app-dir backend

# 2) 另开终端执行自动化测试（依赖服务已启动）
.venv/Scripts/python.exe tests/test_core.py
.venv/Scripts/python.exe tests/test_api.py
.venv/Scripts/python.exe tests/ui_smoke.py
.venv/Scripts/python.exe tests/ui_empty_states.py
.venv/Scripts/python.exe tests/ui_overflow_check.py

# 3) 真实 B站下载（视频 / 仅音频）
.venv/Scripts/python.exe tests/e2e_bilibili.py https://www.bilibili.com/video/BV1GJ411x7h7 video
.venv/Scripts/python.exe tests/e2e_bilibili.py https://www.bilibili.com/video/BV1GJ411x7h7 audio
```

> 提示：`test_api.py`、`ui_smoke.py` 会写入测试记录并创建/取消任务；`e2e_bilibili.py` 会真实下载文件到 `downloads/bilibili/`。正式演示前建议执行第 1 步重置为干净种子并清空 `downloads/` 下的测试产物。

---

## 8. 2026-12-29 补充修复验证（用户实测反馈）

### 8.1 现象

用户在界面下载 B站视频 `BV19skpzkEaB`（标题「一份正式公开声明。#古埃及寓言#古埃及神话」），任务中心显示 `已完成 100%`，但文件库没有对应记录；且任务详情的 `file_name` 为乱码（形如 `һʽ…f30280.m4a`）。

### 8.2 根因

- 磁盘上实际产物存在：`downloads/bilibili/一份正式公开声明。#古埃及寓言#古埃及神话.mp4`，5,826,477 字节。
- 该机 Python 为 3.13 且以冻结程序方式分发 yt-dlp，未设置 `PYTHONIOENCODING` 时其 stdout 使用系统编码（GBK/cp936）写入管道；调度器用 `subprocess.Popen(..., text=True, encoding="utf-8", errors="replace")` 读取，`[Merger] Merging formats into "…"` 行中文字节被替换为 `�` → `produced` 得到的路径不存在 → `_register_files` 跳过；同时任务 `file_name` 被写为乱码。
- 另发现 Starlette 1.11.2 的 `FileResponse` 不再接受 `as_attachment` 参数，文件库下载接口返回 500（此前仅测了 404 路径，未覆盖真实存在文件）。

### 8.3 修复与复测

- 见 §5 缺陷 #7、#8。
- 真实中文标题端到端（新任务 `T-a689dc99f10a`，BV1uv411q7Mv，360P）：`downloading 45% → 合并 → completed 100%`，`total_size = 21,863,452`，`file_name = 爆肝９８小时！在MC中还原糖调小镇.mp4`，`/api/files` 出现且 `exists=true`。
- 恢复用户原始库并重启后：启动日志 `[scheduler] 自愈补登记 B 站产物 1 个`；`/api/files` 共 3 条，其中 `一份正式公开声明。#古埃及寓言#古埃及神话.mp4`（task `T-6385e9d3e726`，5,826,477 bytes，`exists=true`）；下载接口 200、`video/mp4`、附件头、`ftyp` 魔数正确。

### 8.4 设置页 Cookie 获取教程（用户需求）

- `frontend/src/views/SettingsView.vue`：B站与夸克 Cookie 卡片下各新增可折叠 `<details class="cookie-guide">` 简易教程（默认折叠）。
  - B站：登录 → F12 → Network → 刷新/访问视频页 → 请求右键 Copy as cURL (bash) → 取 `-H 'cookie: ...'` 整串 → 粘贴保存；说明只需 `SESSDATA`、`bili_jct`、`DedeUserID`，Cookie 为登录凭证需保密，过期重新获取，不绕过大会员/DRM。
  - 夸克：登录 pan.quark.cn → F12 Network → 找 `drive-pc.quark.cn`/`pan.quark.cn` 请求 → Request Headers 的 `cookie:` → 粘贴保存；说明接口变动/验证码时返回明确错误。
- UI 冒烟新增 3 项断言（共 51 项）：教程数量 2、默认折叠、展开后含 `F12`/`SESSDATA`/`Copy as cURL`；截图 `data/logs/ui/05_settings_cookie_guide.png`。

### 8.5 夸克分享解析修复（用户 2026-12-29 截图反馈：解析成功但仅 1 个文件夹 / 0 B / 不可选）

- 复现：对截图中的 `https://pan.quark.cn/s/52e80d3ff1bd#/list/share` 解析，旧实现返回 `file_count=1, total_size=0, files=[{name:"Ascend to ZERO", is_dir:true}]`；实际该分享根目录是文件夹，内部有 `Ascend to ZERO.rar`（2,254,388,611 bytes）。
- 修复：`backend/app/adapters/quark.py` 递归展开文件夹并给出相对路径与真实大小；错误分类改为按接口 `code` 精确区分 `invalid` / `auth_required` / `api_changed`；新增 Cookie 登录态探测 `cookie_logged_in`。前端 `ParseView.vue` 夸克卡片改为列出可勾选文件（带路径与大小）、显示「来自 N 个文件夹」、Cookie 状态与失效提示；`routers/parse.py` 记录更完整的解析结果与操作日志；`scheduler.py` 夸克失败原因细分为三种明确指引。
- 复测：
  - 接口：`POST /api/parse/quark` 返回 `file_count=1, folder_count=1, total_size=2254388611, files[0].path="Ascend to ZERO/Ascend to ZERO.rar"`；失效分享 `400 [invalid] 分享不存在或已失效：分享不存在`。
  - 浏览器（真实 Chrome 1440×900）：卡片显示「共 1 个文件（来自 1 个文件夹）· 总大小 2.1 GB」、文件已默认勾选、`确认创建` 按钮可用，页面无 JS 错误；截图 `data/logs/ui/06_quark_card.png`。
  - 通过 `/api/parse/confirm` 创建夸克任务后：因接口不可下载，任务在下载阶段明确 `failed`，`error` 为「已保存的夸克 Cookie 不是有效登录态（可能已过期或被风控）：请重新获取并覆盖保存后再重试」——如实失败，不伪造成功。
  - 自动化：`test_core` 55/55、`test_api` 73/73（连续两次）、`ui_smoke` 51/51、`ui_empty_states` 11/11；测试数据与下载残留已清理，数据库恢复为用户原库（5 任务 / 3 文件 / 9 解析记录）。
- 说明：该轮时用户保存的夸克 Cookie 缺少 `__pus`/`__puus` 等登录态字段（`member` 接口返回 `require login [guest]`），且当时接口路径参数不正确，夸克真实下载未实现。

### 8.6 夸克真实下载实现（用户 2026-12-29 截图反馈：「能想办法解决吗」）

- 背景：用户截图显示夸克任务失败，错误为「夸克分享直链/转存接口未公开且当前环境不可验证，无法自动下载…」。用户随后在设置页更新了夸克 Cookie（`member` 接口 200，已登录）。
- 接口实测（2026-12-29，使用用户已保存 Cookie，并清理了全部实测产生的临时项）：
  - 分享 token：`POST /1/clouddrive/share/sharepage/token`；detail 返回 `share_fid_token`（可能每次变化，下载前须重新展开获取）。
  - 建目录：`POST /1/clouddrive/file` `{"pdir_fid":"0","file_name":"LinkHub临时转存-xxxx","dir_path":"","dir_init_lock":false}` → `data.fid`。
  - 转存：`POST /1/clouddrive/share/sharepage/save` body `{"fid_list":[...],"fid_token_list":[...],"to_pdir_fid":<临时目录fid>,"pwd_id":...,"stoken":...,"pdir_fid":<分享内父目录：根为"0"，嵌套文件用其所在文件夹fid>,"scene":"link"}` → `data.task_id` + `task_resp.data.save_as.save_as_top_fids`；用旧字段 `fids/fids_token` 会返回 404 code 41013。轮询 `GET /1/clouddrive/task?task_id=...`，`status==2` 完成，`save_as` 含新 fid 与 `remain_capacity`。**根目录文件与嵌套文件夹内文件（`/s/52e80d3ff1bd` → `Ascend to ZERO.rar` 2.1 GB）均实测转存成功**。
  - 取直链：`POST /1/clouddrive/file/download` `{"fids":[转存后fid]}` → `data[0].download_url`（host `dl-pc-zb.pds.quark.cn`）。直链不带 Cookie 返回 403 XML，**带 Cookie 头返回 200 完整字节**（7570 字节 zip，`PK\x03\x04`）。
  - 清理：`POST /1/clouddrive/file/delete` `{"action_type":2,"filelist":[...],"exclude_fids":[]}`，先删目录内文件再删目录；已删 fid 再删返回 400 code 23004。
- 实现：`backend/app/adapters/quark.py` 新增 `member_capacity` / `create_temp_dir` / `list_personal_dir` / `_save_one` / `get_download_urls` / `delete_personal_items` / `cleanup_temp_dir` / `cleanup_temp_dir_by_fid` / `_stream_download` / `download_share`（直链域名白名单 `*.quark.cn`、`.part` 原子替换、字节数校验、已有完整文件跳过、网络抖动重试 1 次、取消回调、配额预检、成功/失败/取消均清理网盘临时目录）；`scheduler.py` 新增 `_run_quark_task()`（进度节流写库、文件句柄记录供取消清理、`quark_temp_fid` 持久化与清理回调、成功登记文件库并按实际产物校正大小、失败写明 `[code] 原因` 并通知），`cancel_task` 增加夸克本地文件与网盘临时目录清理（等待当前执行实例退出最多约 35 秒）；`ParseView.vue` 夸克卡片提示改为真实下载说明（转存临时占用空间、完成后自动清理）。
- 真实端到端复测：
  - 对用户此前失败的 `T-343e9ae948f4`（`Super Laura Up.zip`，7,570 字节）重试：**completed，progress 100，size 7570，文件 `downloads/quark/Super Laura Up.zip` 魔数 `PK\x03\x04`**；文件库登记 `quark/Super Laura Up.zip`，文件库下载 200 attachment 7,570 字节。
  - 夸克网盘根目录全程仅剩 `PanDL临时转存（可删除）`、`来自：分享`、`我的备份`（无 LinkHub 临时目录残留），用容量从 8,632,253 回到原值（转存占用的 2.1 GB 已释放）。
  - 暂停→继续→完成：验证通过（暂停时临时目录已清理，继续后重新下载完成）；取消竞态（进入 downloading 后立即取消）3 次循环：2 次成功取消并清理（返回耗时 0.04–0.21 秒），本地 `.part`/文件与网盘临时目录均无残留；`[invalid]`/`auth_required`/`quota`/`api_changed` 错误路径由单测覆盖。
  - 自动化：`test_core` **80/80**（新增 25 项夸克真实下载逻辑）、`test_api` **77/77**（新增 3 项真实下载端到端，另将「无效分享」断言改为经真实下载流程返回 `[invalid]`）、`ui_smoke` 51/51、`ui_empty_states` 11/11、`ui_overflow_check` 8/8。
- 已知限制：转存临时占用用户网盘空间（普通用户 10 GB），超出即 `quota` 失败；暂停/继续为重新下载（未实现 HTTP Range 续传）；无进度时取消可能等待当前转存/取直链请求返回（实测 <1 秒，最坏约 35 秒）；2.1 GB 大文件仅验证了转存与清理，未做完整长时间下载；删除的转存文件可能进夸克回收站（未验证）。
- 数据恢复说明：测试期间发现用户本人在浏览器中真实操作过（创建 `T-1db920e0a81d` TinyCore-16.2.iso 种子任务、删除两个种子文件库记录）。验证过程中 `test_api.py` 的一次运行因跳过逻辑缺失删除了 `Super Laura Up.zip` 并与用户文件冲突；已从 10:21 备份恢复数据库（含用户 7 个任务与 3 个文件记录）并重新补齐 `downloads/quark/Super Laura Up.zip`（重新下载 7,570 字节）与 `downloads/bt/TinyCore-16.2.iso`（用用户原磁链经 aria2 重新下载 25,165,824 字节，ISO9660 `CD001` 标识校验通过），现状：7 任务、3 文件均在库且可下载，夸克网盘根目录无残留（仅剩原有 3 个目录），aria2 会话为空。


### 8.7 保留天数清理：手动触发实现与验证（2026-12-29 补充，完成已知限制 #4）

- 背景：需求 §8 设置项包含「保留天数」，此前 `retention_days` 仅存储未执行清理（README §6 已知限制 #4）。本轮补齐为**手动触发**的过期任务清理能力，并在设置页提供入口。
- 后端实现：
  - `scheduler.purge_expired_tasks(days=None)`：读取全局设置 `retention_days`（缺省或非法回退 30，钳制 ≥1），计算 `cutoff = now - days`；仅选择 `status ∈ {completed, failed, cancelled}` 且 `created_at < cutoff` 的任务（跳过 `_running` 中 alive 的实例防竞态）；删除前将其 `FileItem.task_id` 置空 **保留文件库产物与磁盘文件**（与「删除任务记录」语义一致）；返回 `{days, cutoff, removed_tasks, removed_files_links}`。
  - `POST /api/tasks/purge-expired`（`routers/tasks.py`）：仅超管（非超管 403）；body 可选 `{"days": int}`，校验 1–3650（非法 400）；写入操作日志 `module=task action=purge_expired`，detail 含保留天数与清理条数；返回清理结果。
- 前端实现：`SettingsView.vue` 保留天数说明更新为「任务历史保留周期；可点击下方清理」；新增「清理过期任务记录」按钮（仅超管可用，loading 态），点击弹出页面内确认框（说明清理范围、保留文件、不可撤销），确认后调用 `POST /api/tasks/purge-expired` 并以 toast 反馈清理条数；`api/index.js` 新增 `purgeExpiredTasks`。
- 自动化验证：
  - `test_core.py` 新增 `test_retention_purge_logic` 14 项（新增断言前为 80 项）：独立临时 SQLite（替换 `scheduler.SessionLocal`，不触碰用户数据）验证 30 天阈值清理 3 条过期终态（completed/failed/cancelled）、进行中 downloading/queued 保留、未过期保留、文件库旧产物保留且仅解除任务关联、未过期关联保留、更短阈值 days=1 继续清理 2 条且进行中仍保留、重复清理幂等、缺省读取全局 `retention_days=5` 仅清理 6 天前任务且 4 天前保留。结果 **94 通过 / 0 失败**。
  - `test_api.py` 新增 §13 共 12 项：days=0 / days=99999 被拒 400、普通用户 403、管理员 30 天清理返回 200 且 `days=30`、操作日志出现 `purge_expired`（detail 含「清理」条数）；并起**独立临时实例**（随机端口 + 临时 `LINKHUB_DATA_DIR`/`LINKHUB_DOWNLOAD_DIR`，不改用户库）插入 2 条 45 天前终态任务 + 1 条 45 天前 downloading，验证清理 2 条、过期任务从列表消失、进行中与种子任务保留、清理日志写入。结果 **85 通过 / 0 失败**。
  - `ui_smoke.py` 由 51 项增至 **53 通过 / 0 失败**：设置页存在「清理过期任务记录」按钮；点击后弹出页面内确认框（含「清理」「不可撤销」文案）且取消不产生副作用。`ui_empty_states.py` 11/0、`ui_overflow_check.py` 8 页通过。
- 运行数据说明：上述测试会向运行中的数据库写入测试记录（任务/解析/日志/新增测试用户）；测试后已从测试前备份（`linkhub_backup_before_purge_feature.db`，7 任务 / 3 文件 / 2 用户 / 47 操作日志 / 12 登录日志）恢复用户数据库，清理测试产生的 `downloads/.metadata/` BT 元数据残留，并重启后端；恢复后 health 200、前端最新构建产物 `index-c-EKR9o0.js` / `SettingsView-C5oFFVBQ.js` 已托管。
- 未实现/待验证：**后台定时自动清理**（当前仅手动按钮/接口触发）；清理范围仅任务记录，不含日志（操作日志/登录日志按需求只增不删）与文件库产物。

---

### 8.8 本轮 7 项需求实现与验证（2026-12-29 补充，注册 / 普通用户 Cookie / 数据隔离 / 自动清理 / 任务详情 / 文件管理 / 解析页）

> 背景：用户实测后提出 7 项需求（注册账号、普通用户自存 Cookie、数据隔离 + 后台自动执行 `retention_days` 并清理夸克临时目录与 `.part`、任务详情 ETA/队列/速度/每文件进度/失败原因可复制/单任务重试、文件库预览/复制路径/批量删除/类型与大小筛选/存储统计、解析页历史/最近链接/剪贴板/校验提示/友好错误、后续优化建议）。以下为逐项实现与真实运行记录。

#### 8.8.1 注册账号
- 后端：`schemas.RegisterReq`；`auth.py` 新增 `USERNAME_RE = ^[a-zA-Z0-9_]{2,64}$` 与 `_validate_registration()`（400 中文提示：用户名仅限字母/数字/下划线 2–64 位、密码 8–64 位、密码不能含空白、密码需同时包含字母和数字、用户名已存在）；`POST /api/auth/register` 创建角色 `user`，成功后 `create_session` 自动登录，写 `login_logs`（`注册成功并自动登录`）与 `op_logs`（`module=auth action=register`）。
- 前端：`LoginView.vue` 新增「登录 / 注册账号」页签、昵称与确认密码输入、`.field-error` 实时校验、注册模式密码提示「8-64 位，需同时包含字母和数字」、`canSubmit` 校验；注册成功 toast「注册成功，已自动登录」并跳转。
- 验证：`test_core.py` 注册校验 7 断言；`test_api.py` §9b 10 项（含重复用户名 400、非法用户名 400、弱密码/纯数字密码 400、自动登录可访问 `/api/auth/me`、`/api/users` 与 `purge-expired` 403、初始任务与文件为 0）；`ui_smoke.py` 真实浏览器注册 `ui_<hex>` 并进入仪表盘，普通用户导航不含「用户管理」、访问 `/users` 被重定向 `/dashboard`。

#### 8.8.2 普通用户自存 Cookie / 4. 数据隔离
- 后端：`settings.py` `PUT /api/settings` 任意登录用户可保存本人 `cookies["bili:{id}"]` / `cookies["quark:{id}"]`（Fernet 加密），全局字段（`download_root/max_concurrent/speed_limit_per_task/retention_days`）仅超管否则 403「仅超级管理员可修改全局设置；普通用户可保存个人 Cookie」；`GET /api/settings` 返回本人脱敏 Cookie；`logs.py` 四端点改 `get_current_user` 并按 `OpLog.user_id`/`LoginLog.username`/`ParseRecord.created_by` 过滤；`export.py` 导出同样过滤；`parse.py` 历史按 `created_by` 过滤且普通用户防重复仅比对本人任务；`tasks.py`/`files.py`/`notifications`/SSE/dashboard 均按归属隔离；`/api/parse/history` 返回最近历史与最近链接。
- 前端：`AppLayout.vue` 用户菜单按角色显示「系统设置」/「设置 / Cookie」；`router/index.js` 日志页对所有登录用户开放；`LogsView.vue` 顶部徽标「管理员视图：全部日志」/「仅显示本人的日志」；`SettingsView.vue` 非超管全局设置输入 disabled + 提示「普通用户仅可配置个人 Cookie」。
- 验证：`test_api.py` §9 共 23 项（普通用户日志仅本人且条数 < 管理员总量、解析记录仅本人、保存/脱敏/清除本人 B站/夸克 Cookie、管理员 Cookie 不受影响、改全局设置 403、查看/操作 `T-seed-0001` 403、任务/文件列表仅本人、导出 CSV 仅本人行、解析历史结构）；`ui_smoke.py` 保存 Cookie toast「Cookie 已加密保存」并显示「已配置」、日志页「仅显示本人的日志」。

#### 8.8.3 后台自动执行 `retention_days` + 清理夸克临时目录 / `.part`
- 后端：`scheduler.py`
  - 新增 `PURGE_INTERVAL_SEC`（`LINKHUB_AUTO_PURGE_SEC`，默认 3600）、`AUTO_PURGE_GRACE_SEC`（`LINKHUB_AUTO_PURGE_GRACE_SEC`，默认 8）、`_purge_bucket(now)` 与 `_last_purge_window` 防同窗口重复；`auto_purge_tick(force_window=False)` 内 `purge_expired_tasks()` 包 try/except 防异常终止调度。
  - `start_scheduler()` 启动 `_startup_purge`（延迟 grace 秒后 `auto_purge_tick(force_window=True)`）与 `linkhub-scheduler` 线程（每 2 秒 `_tick()`，满并发分支与末尾均调用 `auto_purge_tick()`）。
  - 重写 `purge_expired_tasks(days=None, *, delete_files=True, cleanup_temp=True)`：清理终态且 `created_at < cutoff` 任务（跳过 `_running` alive）→ 删除 `TaskFile` → 删除关联 `FileItem` 记录**与其磁盘文件**（`_safe_under(root, rel)` 防路径穿越）→ 过期孤儿 `FileItem`（`task_id` 为空且过期）→ 按任务 `options.quark_temp_fid` 用 `cookies["quark:{created_by}"]` 解密调用 `quark.cleanup_temp_dir_by_fid` 清理网盘临时转存目录 → 陈旧 `ParseRecord` → 过期 `Session` → `root.rglob("*.part"|"*.ytdl"|"*.temp")` mtime > 24h → `root/.metadata/*.torrent` mtime < cutoff；返回 `{days, cutoff, removed_tasks, removed_files, removed_disk_files, removed_files_links, cleaned_temp_dirs, removed_part_files, removed_metadata_torrents, removed_parse_records, removed_sessions, errors}`；仅在确有清理动作时写 `OpLog(module="task", action="auto_purge_expired", obj="system")` 并给启用超管写 `Notification(title="自动清理完成", level="info")`。
  - `routers/tasks.py` `/purge-expired` detail 文案更新为完整清理项；删除任务时同步 `sa_delete(TaskFile)`。
- 验证：
  - `test_core.py` 新增 `test_r6_task_progress_and_cleanup()`：临时目录验证 `.part/.ytdl` 48h 旧文件删除而 `fresh.part` 保留、`.metadata/old.torrent`（40 天前 mtime）删除而 `new.torrent` 保留；mock `quark_adapter.cleanup_temp_dir_by_fid` 验证使用任务创建者 Cookie 清理 `quark_temp_fid="tmpfid123"`（`cleaned_temp_dirs==1`、`calls[0]==("__pus=abc","tmpfid123")`）；孤儿过期文件记录+磁盘删除、未过期孤儿保留、关联未过期任务文件不误删；`auto_purge_tick` 首轮执行 1 次 / 同窗口跳过 / `force_window=True` 再执行 1 次。
  - `test_api.py` §13c 真实计时：临时实例以 `LINKHUB_AUTO_PURGE_GRACE_SEC=1`、`LINKHUB_AUTO_PURGE_SEC=2` 启动，插入 45 天前过期任务 + 文件库记录 + 磁盘文件 `bt/autoold.iso` + 48h 旧 `stale.part`，**不调用任何清理接口**，30 秒内轮询确认任务、文件记录、磁盘文件、`.part` 全部消失，`op_logs.action='auto_purge_expired'` 出现，`T-seed-*` 保留，`notifications.title='自动清理完成'` ≥1 —— **全部 PASS**。
  - 真实后端重启后 `data/linkhub.db` 出现 `task_files` 表；`data/backend_r5.log` 无 `[scheduler] auto purge error` / Traceback；启动后真实库未过期，无清理日志/通知副作用（op_logs 55、notifications 8 不变）。
  - 独立临时实例验证 `DELETE /api/tasks/{id}` 同时删除该任务 `task_files` 行（`before=1 after=0 task_remain=0 other_keep=2`，PASS）。
- 限制/待验证：多实例部署下各进程独立巡检无分布式锁；操作日志/登录日志按需求只增不删；`downloads/.aria2/session.txt` 不自动裁剪；后台自动清理的真实库过期场景未实际等待 8 秒验证（仅在临时实例用 1 秒延迟真实验证）。

#### 8.8.4 任务详情增强
- 后端：`models.TaskFile`（`task_files` 表：`id, task_id, idx, name, size, completed, selected, status, updated_at`）；`scheduler.py` 新增 `_set_task_files`（upsert/删除多余 idx/推断 status）、`_task_files_for`（返回 `[{index,name,size,completed,selected,status,progress,done}]`）、`_eta_seconds(total, done, speed)`、`_update_quark_file_progress`，并在 `_monitor_ytdlp`/`_monitor_aria2`/`_run_quark_task(+plan_cb)` 写入每文件进度；`quark.download_share(..., plan_cb=)` 确认后回调文件计划；`tasks.py` `task_detail` 新增 `eta_seconds`（下载中且速度 >0）、`queue_position/queue_total`（queued 状态按 `created_at, id` 排序）、`file_progress`。
- 前端：`TasksView.vue` 详情新增「实时速度」「预计剩余（ETA）」（`fmtEta`）「队列位置」（「第 x 位 / 共 y 个排队任务」）「每文件进度」（图标 + 字节 + 百分比 + 进度条）；失败原因经 `friendlyError()` 转换并加「📋 复制」按钮（`copyText` + toast），下方保留原始信息；`failed/cancelled` 详情底部加「重试任务」按钮。
- 验证：`test_core.py` ETA 4 断言、`_task_files_for`/`skipped`/`_update_quark_file_progress`（a completed、b downloading 50%、c pending/skipped）/replace 清多余行；`test_api.py` §14（真实库种子详情字段齐全且非下载/排队为 null；临时库 3 条 queued + 1 条 downloading(total 10,000,000/done 2,000,000/speed 1,000,000) → **`eta_seconds == 8.0`**、`file_progress` 2 条、queued `queue_position/queue_total` 为整数且 `total ≥ pos`）；`ui_smoke.py` 详情含 ETA/队列位置/实时速度、失败/取消任务「重试任务」、`.alert-danger` 内「复制」按钮。

#### 8.8.5 文件管理增强
- 后端：`routers/files.py` 整体重写 —— 扩展名→`kind`（`image/video/audio/archive/doc/other`）；`list_files` 支持 `kind`、`min_size`/`max_size`、关键字与分页，返回 `stats{scope_total, scope_size, by_kind, by_source}`（用户可见范围口径）与 `usage`（当前筛选口径），每项含 `kind/kind_label/previewable/abs_path`；`GET /api/files/{id}/preview` 以 `inline` 返回（`mimetypes.guess_type`）；`POST /api/files/batch-delete`（`ids` 非空、≤200，返回 `deleted/skipped/failed/deleted_ids/failed_items`，仅 `deleted>0` 时写 `action=batch_delete` 日志）；`download` 使用归属校验。
- 前端：`FilesView.vue` 整体重写 —— 存储占用统计卡（总数/总占用/按类型/按来源条与占比条）；来源/类型/大小预设与自定义区间/关键字筛选；`DataTable` 新增 `selectable/selected` 复选框列与全选、行高亮，选中显示「批量删除（N）」+ 页面内确认框（不可恢复）；「预览」弹窗（blob URL + `<img>`/`<video controls autoplay>`/`<audio controls>`，卸载时 revoke）；「复制路径」复制 `abs_path`。
- 验证：`test_core.py` `kind_of` 6 断言；`test_api.py` §13b 15 项（stats 结构、项字段、`scope_total==total`、`kind=archive` 筛选、`min_size=10485760`、`max_size=1048576` 条数一致、真实视频 `preview` 200 `video/` `inline` 且长度 >1000、`abs_path` 存在、普通用户预览他人 403、空 ids 400、普通用户批量删除他人记录 `skipped=1/deleted=0`、管理员 `[id, 999999]` `deleted=1/skipped=1` 且磁盘文件已删、`batch_delete` 日志存在）；`ui_smoke.py` 统计/筛选/复制路径/批量删除确认框/预览弹窗；`ui_empty_states.py` 11/0（mock 无 `stats` 时统计卡不渲染且不报错）。

#### 8.8.6 解析页增强
- 前端：`ParseView.vue` 新增「📋 从剪贴板识别」（`navigator.clipboard.readText()`，不支持/被拒时提示手动粘贴 Ctrl+V；含链接自动提取）、字符计数超限提示、`onRawInput` 实时提示、空输入/超长校验提示、「最近解析过的链接」快捷标签（点击即填并提取）、可展开「解析历史」（含复用）、三处错误卡片与创建/上传失败 toast 统一 `friendlyError()`；后端新增 `GET /api/parse/history`（按 `created_by` 隔离，返回最近 20 条解析 + 最近 30 个链接）。
- `utils/format.js` 新增 `friendlyError(raw)`：将 `[invalid]/[auth_required]/[api_changed]/[network]/[timeout]/[quota]/[unsupported]/[cancelled]/[not_found]/[vip_required]` 等错误码映射为人能看懂的中文原因并附「（原始信息：…）」，无码时按 SESSDATA/登录态、getaddrinfo/ProxyError、timeout、接口变化等关键字兜底。
- 验证：`test_api.py` §9 校验 `GET /api/parse/history` 结构与本人隔离；`ui_smoke.py` 解析页含「从剪贴板识别」「最近解析过的链接」且解析后 `.link-chip` ≥1；`ui_empty_states` 11/0 无回归。

#### 8.8.7 构建与运行状态
- `npm run build` 成功，最新产物 `dist/assets/index-DEvS7TyL.js`（182,208 B）、`index-CR39I3r3.css`（22,328 B）。
- 最终后端以最新代码重启（`data/backend_r5.log`），`/api/health` 200、`GET /` 200 且引用 `assets/index-DEvS7TyL.js`；`data/linkhub.db` 表含 `task_files`；真实库为 8 任务 / 3 文件 / 2 用户 / 24 解析 / 55 操作日志 / 18 登录日志 / 8 通知（测试前备份 `linkhub_backup_before_r5_tests.db` 已恢复，无测试用户残留）；`downloads/` 保留 `bilibili/…mp4`（5,826,477 B）、`bt/TinyCore-16.2.iso`（25,165,824 B）、`quark/Super Laura Up.zip`（7,570 B）；`downloads/.metadata/` 为空、`downloads/.aria2/session.txt` 为空。
- 最后改动说明：`delete_task` 中 `sa_delete(TaskFile)` 在完整回归测试之后提交，已用独立临时实例单独验证通过（见 §8.8.3）。

---

### 8.9 云端发布（WorkBuddy 应用发布，2026-12-29）

- 发布方式：单端口 HTTP 服务（Python/uvicorn），`startCmd = python -m uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --app-dir backend`，`installCmd = pip install -r backend/requirements.txt`。
- 发布前适配（均在本地验证通过）：
  1. 云端只上传源码并排除 `frontend/dist`/`node_modules`，因此将构建产物同步到根目录 `web/`，`main.py` 依次查找 `frontend/dist` 与 `web` 作为静态资源目录；
  2. 增加访问统计脚本（`frontend/index.html` 与构建产物）；
  3. 初始管理员密码支持 `LINKHUB_ADMIN_PASSWORD`（或 `LINKHUB_RANDOM_ADMIN_PASSWORD=1`），并修复改造时 `SUPER_ADMIN` 常量缺失；
  4. 首次模拟发布发现云网关会改写/占用 `Authorization` 头导致登录后所有接口 401，故 `deps.py` 新增 `X-Auth-Token` 请求头鉴权（优先读取，保留 `Authorization: Bearer` 兼容），前端 axios 拦截器与 SSE fetch 同时发送两种头；
  5. 模拟云端使用本机数据库时发现 `download_root` 为 Windows 路径在 Linux 沙箱不存在导致 `/api/dashboard`、`/api/settings` 500，`get_settings()` 增加「下载根目录不存在时回退当前环境默认下载目录」，`disk_free_bytes`、`read_settings` 对磁盘查询加异常兜底；`decrypt_secret` 对无法用当前密钥解密的密文返回空串（设置页按未配置处理，不 500）。
- 发布结果：`https://linkhub-download.app.workbuddy.host/?sharecode=6FSIXRNIAA`（应用名「LinkHub 下载管理」，`deployedAs=http-service`，`verified=true`）。
- 线上真实校验（2026-12-29 12:5x）：首页 200 且引用最新构建 `index-BxV2T-ij.js`、含 analytics 脚本；bundle 200（182,236 B）；普通用户注册 200；`X-Auth-Token` 下 `me/dashboard/tasks/files/settings/parse/history/notifications` 均 200；管理员 `me/dashboard/settings/tasks/logs/users` 均 200；普通用户访问 `/api/users` 403；`/api/settings` 返回 `download_root=/workspace/downloads`、`disk_free` 正常；文件库 4 条记录 `exists=true`，`GET /api/files/6/download` 200（24,126,032 B，video/mp4）、`GET /api/files/5/download` 200（7,570 B，application/zip）。
- 注意事项（如实说明）：
  - 发布上传了当前工作区数据（`data/linkhub.db`、`data/.secret_key`、`downloads/` 真实产物），因此云端包含本机任务/文件/用户与加密 Cookie，且初始管理员与 `demo` 演示账号使用默认密码；分享链接凭 `sharecode` 访问，建议登录后立即修改管理员与 demo 密码；
  - 每次重新发布会用本地 `data/` 覆盖云端数据（云端注册的测试用户 `cloud*`/`pub*`/`live*` 已被本次发布覆盖重置，仅保留最后一次发布后的本地库内容）。

### 8.10 云端 B 站下载链路修复（2026-12-29 下午，第二轮发布）

线上实测发现首版发布后夸克解析 200、但 B 站解析 400（`CERTIFICATE_VERIFY_FAILED: unable to get local issuer certificate`），且仅音频任务在下载 100% 后因转码阶段以非 0 退出被标记失败并留下残留文件，重试触发 `HTTP 416`。逐项定位修复并 4 次重新发布验证：

1. **证书链环境差异**：`backend/app/adapters/bilibili.py` 新增证书回退——探测或下载因 `CERTIFICATE_VERIFY_FAILED` 失败时，用 `--compat-options no-certifi` 切换到系统 CA 库重试（仍做完整 TLS 校验，**不使用** `--no-check-certificates`）；成功后记忆该模式。证书模式持久化到 settings 表（`bili_cert_mode`），跨进程重启/先建任务后下载均生效；下载阶段默认优先系统 CA 库，失败则回退 certifi 再重试一次（`scheduler._run_task` 中 `_spawn_bili` + 证书错误判定 + 状态恢复）。
2. **平台判断缺陷**：`backend/app/config.py` 的 `find_ffmpeg/find_aria2c/find_ytdlp` 原先把仓库内 Windows 版 `bin/ffmpeg.exe`、`bin/aria2c.exe` 在 Linux 沙箱也当可用，导致云端误报 `ffmpeg:true` 实际不可执行、转码失败。改为按 `os.name` 选择候选名并优先 `PATH`；云端 `/api/parse/env` 现如实返回 `{"ytdlp":true,"aria2":false,"ffmpeg":true}`（Linux 自带 yt-dlp/ffmpeg，无 Linux 版 aria2c）。
3. **HTTP 416 防护**：下载参数新增 `--no-continue`；任务失败时清理 yt-dlp 已产出的残留文件（`produced` + 运行句柄记录的 `files`），避免重试时 Range 416。
4. **失败原因可定位**：`_monitor_ytdlp` 记录最后一条错误行（`ERROR:`/`ffmpeg` 等），失败时写入 `task.error`（`yt-dlp 退出码 N：<末尾错误>`），并把返回值改为 `True/False/None` 供上层回退判断。
5. **无 ffmpeg 时不再强制转码**：`build_download_args` 在 `FFMPEG_PATH` 缺失时，“仅音频”直接下载 `bestaudio/best`，指定清晰度退化为 `{quality}/best`；前端解析页相应提示与输出标签同步为「仅音频（原始音频流）」，并重新构建前端、同步 `web/`（最新 `index-Dvz-I6b4.js`）。
6. **发布启动命令端口修正**：平台健康检查使用 3000 端口，`startCmd` 改为 `--port ${PORT:-3000}`（此前 `8000` 导致 `SITES_START_FAILED`）。
7. **发布过程异常**：遇到一次 `SITES_UPLOAD_FAILED`（`UND_ERR_CONNECT_TIMEOUT`，retryable=true），重试一次成功。

验证结果（本机测试与线上实测）：

| 项 | 结果 |
|---|---|
| `tests/test_core.py` | **154 通过 / 0 失败**（新增平台二进制解析、证书回退、`--no-continue`、无 ffmpeg 退化等 19 项断言） |
| 线上 `GET /` | 200，引用 `index-Dvz-I6b4.js`，含 analytics 脚本 |
| 线上 `/api/parse/env` | `{"ytdlp":true,"aria2":false,"ffmpeg":true}`（如实反映云端环境） |
| 线上 B 站探测 | 200，标题「一份正式公开声明。#古埃及寓言#古埃及神话」，清晰度 1080P/720P/480P/360P |
| 线上 B 站 360P 视频任务 | completed，mp4 5,826,477 B，文件入库并 `exists=true` |
| 线上 B 站 720P 合并下载任务 | completed（约 4.6 s），mp4 5,826,477 B |
| 线上 B 站仅音频任务（未先探测直接建任务） | completed，mp3 2,809,600 B（证书回退 + 转码成功） |
| 线上清理 | 验证任务与遗留 mp3 已删除；最终库为 **9 任务 / 4 文件 / 3 用户**，4 个文件均 `exists=true`，`GET /api/files/3/download` 200（5,826,477 B，`video/mp4`）；`/api/dashboard`、`/api/settings` 均 200 |
| 线上 BT | **待验证**：云端无 Linux 版 aria2c（`aria2:false`），BT 下载在云端不可用（界面会如实提示缺少 aria2）；本机版 BT 能力不变 |

---

### 8.11 平台共享 Cookie、短时下载票据与原生下载（2026-12-29）

**背景**：分享链接给其他用户后，新注册用户没有 B 站/夸克 Cookie，B 站解析 412、夸克下载缺鉴权；同时前端下载走 XHR Blob，大文件易超时/占内存。

1. **平台共享 Cookie 回退**（`backend/app/cookie_store.py` 新建）：`resolve_cookie(kind, user)` 解析顺序 —— ① 用户本人 Cookie 优先；② 否则，若请求者是超管或超管开启 `share_platform_cookies` 开关，且存在平台共享 Cookie（`cookies` JSON 中 `bili:shared` / `quark:shared`，Fernet 加密），回退共享；③ 否则 none。`parse.py`（B 站/夸克）、`scheduler.py`（解析与下载/清理）统一改用该解析。设置页新增「平台共享 Cookie」卡片：超管可保存/清除两个共享 Cookie、切换共享开关；接口只返回脱敏状态（`has_*_shared`、`*_shared_masked`）与 `effective_*_cookie_source`，**不下发明文**；普通用户修改共享 403。
2. **短时下载票据**（`models.py` 新增 `download_tickets` 表；`routers/files.py`）：`POST /api/files/{id}/ticket`（归属校验，10 分钟有效，返回 `ticket/expires_at/url`）→ `GET /api/files/download-by-ticket/{token}`（无需请求头鉴权，浏览器原生 `<a download>` 触发浏览器下载器，大文件不占前端内存、不被 XHR 超时打断）。前端 `api/index.js` 新增 `createDownloadTicket` / `nativeDownload`，文件库与任务详情下载按钮改为票据原生下载，失败回退 Blob。
3. **任务详情文件下载**：`TasksView.vue` 产出文件行新增「下载」按钮；`task_detail` 的 `files` 增加 `id` 与 `exists`。
4. **验证**：
   - 本机独立临时实例 `tests/test_share_and_ticket.py` **24 通过 / 0 失败**（共享保存/脱敏/明文不下发、新用户回退 `shared`、关闭开关后 `none`、普通用户改共享 403、个人优先 `user`、未登录领票 401、无权限 403、领票后票据下载 200 且内容一致、伪造票据 401、票据绑定文件）。
   - 本机真实实例用 `demo` 账号实测：B 站解析 200、360P 任务 completed、文件 8 下载 200；新用户解析回退共享 `cookie_source: shared`。
   - 前端已重新构建并同步 `web/`（最新 bundle `index-RNLpF6Pc.js` 182.38 kB，`SettingsView/TasksView/FilesView/ParseView` 等 chunk 更新）。

### 8.12 云端 aria2 自举（让线上 BT 可用，2026-12-29）

**问题**：云沙箱（Linux）没有 `aria2c`，`apt-get` 源中也无 aria2（`E: Unable to locate package aria2`）；GitHub 等下载通道被网关拦截。`/api/parse/env` 线上原为 `aria2:false`。

**实现**（`backend/app/aria2_bootstrap.py` 新建；`main.py` 启动钩子 `on_startup`、`config.py` `find_aria2c`、`adapters/bt.py` `_aria2c_bin`、`routers/parse.py` `env_check` 改为运行时解析）：
1. 启动时 `apply_linux_bootstrap()`：① PATH/缓存已有可运行的 `aria2c` → 复用；② `apt-get install -y -qq aria2`（180s 超时）；③ 失败则从 Debian 镜像（多镜像回退：清华 / 阿里云 / 中科大 / deb.debian.org）下载 `aria2_1.37.0%2Bdebian-3_amd64.deb` 与 `libaria2-0_1.37.0%2Bdebian-3_amd64.deb`，Python 解析 ar 归档 + `data.tar.xz` 提取 `usr/bin/aria2c` 与 `usr/lib/.../libaria2.so.0`，落地 `DATA_DIR/bin/aria2/`。
2. **依赖补齐**：解包后用 `ldd` 检测缺失动态库，按 `_EXTRA_DEBS` 从镜像下载对应 deb（当前仅 `libssh2.so.1` ← `libssh2-1t64_1.11.1-1%2Bdeb13u2_amd64.deb`），提取 `.so` 写入 `lib/`，校验 `--version` 可运行；版本标记 `.aria2_version` 用于缓存版本管理，但**缓存存在时优先复用/补库**，不因版本标记缺失而重复下载（规避镜像限流）。
3. **架构支持**：`platform.machine()` 映射（x86_64→amd64、aarch64→arm64）。
4. **如实诊断**：仅超管可用 `GET /api/parse/aria2-diagnose`（平台/架构/候选路径/镜像探测/关键库存在性/缺失库/缓存可运行性/最近结果）与 `POST /api/parse/aria2-selftest`（在临时目录从零执行完整安装流程，不动现有缓存）。
5. **不误报**：`find_aria2c()` 与 `apply_linux_bootstrap()` 在 Linux 下实际执行 `aria2c --version` 验证；自举失败会清空无效路径，`/api/parse/env` 不再把缺库缓存误报为 `aria2:true`。

**验证**：
- 本机 `tests/test_aria2_bootstrap.py` **31 通过 / 0 失败**（离线夹具 `tests/fixtures/aria2/`：ar 解析、tar 提取、ELF 头、`_install_from_deb`、`_install_extra_lib`、多镜像常量、diagnose/selftest 结构）。
- **线上实测**（`https://linkhub-download.app.workbuddy.host`，超管）：
  - 诊断最初结果：`machine=x86_64`、`apt rc=100`（`Unable to locate package aria2`）、初版 deb 包 `debian-4+b1` 缺 `libxml2.so.16 / libssh2.so.1`；改用 `debian-3` 后缺 `libssh2.so.1`；补齐后 `missing_libs=[]`、`cache_runnable=true`。
  - **从零自检通过**：`POST /api/parse/aria2-selftest` → `ok=true, how=deb, missing_libs=[], runnable=true, version=["aria2 version 1.37.0"]`（全新临时目录，使用阿里云/中科大镜像；清华镜像对云端 403）。
  - `/api/parse/env` → `{"ytdlp":true,"aria2":true,"ffmpeg":true}`。
  - **BT 端到端**：`POST /api/parse/bt/metadata` 返回 `metadata_pending` 与 gid，说明 aria2c 已在云端被拉起并通过 RPC 响应；测试元数据已取消，无残留。
  - 线上发布过程中遇到一次 `SITES_SANDBOX_UNAVAILABLE`（retryable=true），按提示重试一次成功。
- 遗留说明：云端 bt 的真实下载速度取决于沙箱网络与做种情况（本次仅验证元数据/RPC 可用性，未做完整 BT 下载耗时验证）；云端数据每次重新发布会被本地 `data/` 覆盖（本地 `data/linkhub.db` 无 `data/bin/aria2` 目录，云端已自举的缓存在重新发布后需重新自举，自检证明可从零完成，约需数秒网络下载）。
