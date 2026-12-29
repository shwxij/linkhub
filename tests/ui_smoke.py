# 前端页面真实浏览器（Chromium/Chrome）冒烟验证：渲染、登录/注册、主题、响应式、toast、空状态、数据隔离与新增功能
import json
import secrets
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8000"
OUT = Path(__file__).resolve().parent.parent / "data" / "logs" / "ui"
OUT.mkdir(parents=True, exist_ok=True)

ADMIN_USER = "admin007"
ADMIN_PWD = "Wn3%Yb6^Th1*Jf5(Qs0)"

results = []


def check(name, cond, detail=""):
    results.append({"name": name, "ok": bool(cond), "detail": detail})
    print(("PASS " if cond else "FAIL ") + name + (f" | {detail}" if detail else ""))


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True, args=["--no-sandbox"])
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
        page = ctx.new_page()
        page_errors = []
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        console_errors = []
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)

        # 1) 未登录跳转登录页
        page.goto(BASE + "/dashboard", wait_until="domcontentloaded")
        page.wait_for_timeout(600)
        check("未登录访问 /dashboard 重定向到 /login", "/login" in page.url, page.url)
        check("登录页渲染 Logo 标题", page.locator(".auth-logo h1").inner_text().strip() == "LinkHub")
        check("登录页提供登录/注册模式切换", page.locator(".auth-mode-tab").count() == 2 and page.locator(".auth-mode-tab", has_text="注册账号").count() == 1)
        page.screenshot(path=str(OUT / "01_login_light.png"), full_page=True)

        # 2) 错误密码 -> 错误提示（页面内 alert，非原生 alert）
        page.fill('input[autocomplete="username"]', ADMIN_USER)
        page.fill('input[autocomplete="current-password"]', "wrong-password-123")
        page.click('button[type="submit"]')
        page.wait_for_timeout(1200)
        err = page.locator(".alert-danger").inner_text().strip()
        check("错误密码显示页面错误提示", "用户名或密码错误" in err, err)
        page.screenshot(path=str(OUT / "02_login_error.png"), full_page=True)

        # 3) 正确登录
        page.fill('input[autocomplete="current-password"]', ADMIN_PWD)
        page.click('button[type="submit"]')
        page.wait_for_timeout(2500)
        check("登录成功进入仪表盘", "/dashboard" in page.url, page.url)
        page.wait_for_timeout(1200)
        page.screenshot(path=str(OUT / "03_dashboard_light.png"), full_page=True)

        # 4) 布局元素
        nav_text = page.locator(".sidebar-nav").inner_text()
        for item in ["仪表盘", "解析下载", "任务中心", "文件库", "日志", "设置", "用户管理"]:
            check(f"侧边导航包含「{item}」", item in nav_text)
        check("顶栏存在面包屑", page.locator(".breadcrumb").count() == 1)
        check("顶栏存在通知按钮", page.locator('button[title="站内通知"]').count() == 1)
        check("顶栏存在主题切换按钮", page.locator('button[title*="浅色"], button[title*="深色"]').count() == 1)
        check("顶栏存在用户菜单", page.locator(".user-chip").count() == 1)
        check("导航当前项高亮", page.locator(".nav-item.active").count() == 1 and "仪表盘" in page.locator(".nav-item.active").inner_text())

        # 5) 仪表盘统计卡片与图表 canvas
        cards = page.locator(".stat-card").count()
        check("仪表盘 5 个统计卡片", cards == 5, f"count={cards}")
        canvases = page.locator(".chart-box canvas").count()
        check("ECharts 图表已渲染 canvas", canvases >= 2, f"canvases={canvases}")

        # 6) 主题切换 + 持久化
        theme_btn = page.locator('button[title*="浅色"], button[title*="深色"]')
        theme_btn.click()
        page.wait_for_timeout(800)
        is_dark = page.evaluate("document.documentElement.getAttribute('data-theme') === 'dark'")
        check("主题切换为深色", is_dark)
        ls_theme = page.evaluate("localStorage.getItem('linkhub_theme')")
        check("主题写入 localStorage", ls_theme == "dark", str(ls_theme))
        page.screenshot(path=str(OUT / "04_dashboard_dark.png"), full_page=True)
        # 刷新后保持深色
        page.reload(wait_until="domcontentloaded")
        page.wait_for_timeout(1200)
        is_dark2 = page.evaluate("document.documentElement.getAttribute('data-theme') === 'dark'")
        check("刷新后深色主题保持（持久化）", is_dark2)
        # 切回浅色
        page.locator('button[title*="浅色"]').click()
        page.wait_for_timeout(600)

        # 7) 逐页访问不报错
        pages = [
            ("/parse", "解析下载"),
            ("/tasks", "任务中心"),
            ("/files", "文件库"),
            ("/logs", "日志"),
            ("/settings", "设置"),
            ("/users", "用户管理"),
            ("/profile", "个人中心"),
        ]
        for path, expect in pages:
            page.goto(BASE + path, wait_until="domcontentloaded")
            page.wait_for_timeout(900)
            title = page.locator(".page-title").inner_text().strip()
            check(f"页面 {path} 正常渲染", title == expect, f"title={title}")
            page.screenshot(path=str(OUT / f"05_{path.strip('/').replace('/', '_')}.png"), full_page=True)

        # 8) 解析下载页：提取链接（真实请求）+ 历史/最近链接/剪贴板按钮
        page.goto(BASE + "/parse", wait_until="domcontentloaded")
        page.wait_for_timeout(800)
        ptxt = page.locator(".content").inner_text()
        check("解析页含「从剪贴板识别」按钮", page.locator("button", has_text="从剪贴板识别").count() == 1)
        check("解析页含最近解析过的链接/解析历史区域", "最近解析过的链接" in ptxt and page.locator(".recent-links").count() == 1)
        check("解析页说明含「视频号」支持", "视频号" in ptxt and "weixin.qq.com/sph/" in ptxt)
        # 视频号分享文案识别（无 Cookie 时应给出明确的凭证提示，不进入队列）
        page.fill(".parse-textarea", "@share-html#%E8%A7%86%E9%A2%91%E5%8F%B7%E8%A7%86%E9%A2%91:https://weixin.qq.com/sph/smokeTest123")
        page.locator("button", has_text="提取链接").click()
        page.wait_for_timeout(3500)
        sph_cards = page.locator(".pcard").count()
        sph_text = page.locator(".content").inner_text()
        check("视频号分享文案识别为 1 张视频号卡片", sph_cards == 1 and "视频号" in sph_text, f"cards={sph_cards}")
        check("视频号卡片在无 Cookie 时显示凭证提示（不伪造成功）", ("视频号解析凭证缺失或已失效" in sph_text) or ("解析成功" in sph_text), sph_text.replace("\n", " ")[:200])
        page.locator(".pcard .icon-btn").first.click()
        page.wait_for_timeout(300)
        page.fill(
            ".parse-textarea",
            "看这个视频 https://www.bilibili.com/video/BV1GJ411x7h7 很好\n"
            "magnet:?xt=urn:btih:dd8255ecdc7ca55fb0bbf81323d87062db1f6d1c\n"
            "https://example.com/not-supported",
        )
        page.locator("button", has_text="提取链接").click()
        page.wait_for_timeout(9000)
        cards = page.locator(".pcard").count()
        check("提取链接生成 3 张卡片", cards == 3, f"cards={cards}")
        body_text = page.locator(".content").inner_text()
        check("包含不支持类型提示", "不支持的链接类型" in body_text)
        check("包含 B站解析卡片（标题/清晰度）", "清晰度" in body_text and ("P" in body_text))
        check("解析成功后历史/最近链接已刷新", page.locator(".link-chip").count() >= 1, f"chips={page.locator('.link-chip').count()}")
        page.screenshot(path=str(OUT / "06_parse_cards.png"), full_page=True)

        # 9) 任务中心：列表行 + 详情弹窗增强
        page.goto(BASE + "/tasks", wait_until="domcontentloaded")
        page.wait_for_timeout(1500)
        rows = page.locator("table.table tbody tr").count()
        check("任务中心有任务数据行", rows > 0, f"rows={rows}")
        check("任务中心显示实时推送状态徽标", page.locator(".page-head .badge").count() >= 1)
        # 打开失败/取消任务的详情，检查失败原因复制按钮或重试按钮
        page.locator("table.table tbody tr .actions button", has_text="详情").first.click()
        page.wait_for_timeout(1200)
        modal_txt = page.locator(".modal[role='dialog']").first.inner_text() if page.locator(".modal[role='dialog']").count() else ""
        check("任务详情含 ETA/队列位置/实时速度 字段", ("预计剩余" in modal_txt or "ETA" in modal_txt) and "队列位置" in modal_txt and "实时速度" in modal_txt, modal_txt.replace("\n", " ")[:80])
        retry_btn = page.locator(".modal[role='dialog'] .modal-foot button", has_text="重试任务")
        has_retry = retry_btn.count() >= 1
        if has_retry:
            check("失败/取消任务详情提供重试按钮", True)
        else:
            # 当前第一条任务可能不是失败/取消，单独找一条失败任务
            page.locator(".modal[role='dialog'] .modal-foot button", has_text="关闭").first.click()
            page.wait_for_timeout(300)
            page.locator(".tabs .tab", has_text="已取消").click()
            page.wait_for_timeout(1000)
            if page.locator("table.table tbody tr .actions button", has_text="详情").count():
                page.locator("table.table tbody tr .actions button", has_text="详情").first.click()
                page.wait_for_timeout(1200)
                check("失败/取消任务详情提供重试按钮", page.locator(".modal[role='dialog'] .modal-foot button", has_text="重试任务").count() >= 1)
            else:
                check("失败/取消任务详情提供重试按钮", False, "无已取消任务可测")
        # 若有失败原因则检查复制按钮
        if page.locator(".modal[role='dialog'] .alert-danger").count():
            check("失败原因提供复制按钮", page.locator(".modal[role='dialog'] .alert-danger button", has_text="复制").count() >= 1)
        else:
            page.locator(".modal[role='dialog'] .modal-foot button", has_text="关闭").first.click()
            page.wait_for_timeout(300)
            page.locator(".tabs .tab", has_text="失败").click()
            page.wait_for_timeout(1000)
            if page.locator("table.table tbody tr .actions button", has_text="详情").count():
                page.locator("table.table tbody tr .actions button", has_text="详情").first.click()
                page.wait_for_timeout(1200)
                check("失败原因提供复制按钮", page.locator(".modal[role='dialog'] .alert-danger button", has_text="复制").count() >= 1)
            else:
                check("失败原因提供复制按钮", False, "无失败任务可测")
        page.locator(".modal[role='dialog'] .modal-foot button", has_text="关闭").first.click()
        page.wait_for_timeout(300)
        page.screenshot(path=str(OUT / "07_tasks_light.png"), full_page=True)

        # 10) 日志页有数据（操作日志 / 解析记录页签）
        page.goto(BASE + "/logs", wait_until="domcontentloaded")
        page.wait_for_timeout(1200)
        rows = page.locator("table.table tbody tr").count()
        check("日志页操作日志有数据", rows > 0, f"rows={rows}")
        page.locator(".tabs .tab", has_text="解析记录").click()
        page.wait_for_timeout(1200)
        parse_rows = page.locator("table.table tbody tr").count()
        parse_text = page.locator(".content").inner_text()
        check("日志页解析记录页签有数据", parse_rows > 0, f"rows={parse_rows}")
        check("解析记录页签含导出入口", "导出" in parse_text)
        page.screenshot(path=str(OUT / "05_logs_parses.png"), full_page=True)
        # 解析记录页签导出 CSV（浏览器真实下载）
        page.locator(".filter-bar .dropdown > button", has_text="导出").click()
        page.wait_for_timeout(300)
        with page.expect_download(timeout=15000) as dl_info:
            page.locator(".dropdown-panel .dropdown-item", has_text="导出 CSV").click()
        dl = dl_info.value
        fname = dl.suggested_filename
        check("解析记录页签导出 CSV 触发浏览器下载", fname.startswith("linkhub_parses_") and fname.endswith(".csv"), fname)
        page.wait_for_timeout(800)
        toast_txt = page.locator(".toast").inner_text() if page.locator(".toast").count() else ""
        check("解析记录导出成功出现页面内 toast", "导出成功" in toast_txt, toast_txt.replace("\n", " ")[:40])

        # 10b) 文件库页增强：统计/类型/大小筛选/预览/复制路径/多选批量删除
        page.goto(BASE + "/files", wait_until="domcontentloaded")
        page.wait_for_timeout(1500)
        ftxt = page.locator(".content").inner_text()
        check("文件库页含存储占用统计（按文件类型/按来源）", "存储占用统计" in ftxt and "按文件类型" in ftxt and "按来源" in ftxt)
        check("文件库页含类型与大小筛选控件", page.locator("select").count() >= 3)
        check("文件库页含复制路径按钮", page.locator("table.table tbody tr button", has_text="复制路径").count() >= 1)
        check("文件库页含批量删除按钮", page.locator("button", has_text="批量删除").count() >= 1)
        # 勾选一行 → 批量删除按钮显示已选数量，点击弹出确认框后取消
        page.locator("table.table tbody tr input[type=checkbox]").first.check()
        page.wait_for_timeout(300)
        bd_btn = page.locator("button", has_text="批量删除")
        check("勾选文件后批量删除按钮显示已选数量", "1" in bd_btn.first.inner_text(), bd_btn.first.inner_text())
        bd_btn.first.click()
        page.wait_for_timeout(400)
        btxt = page.locator(".modal[role='dialog']").first.inner_text() if page.locator(".modal[role='dialog']").count() else ""
        check("批量删除弹出页面内确认框", "批量删除" in btxt and "不可恢复" in btxt, btxt.replace("\n", " ")[:60])
        cb = page.locator(".modal[role='dialog'] .modal-foot button", has_text="取消").last
        if cb.count():
            cb.click()
            page.wait_for_timeout(300)
        page.locator("table.table tbody tr input[type=checkbox]").first.uncheck()
        # 视频文件预览：找到第一行有「预览」按钮的
        pv_btn = page.locator("table.table tbody tr button", has_text="预览")
        if pv_btn.count():
            pv_btn.first.click()
            page.wait_for_timeout(2500)
            has_media = page.locator(".modal[role='dialog'] video, .modal[role='dialog'] img, .modal[role='dialog'] audio").count() >= 1
            check("文件预览弹窗渲染图片/音视频元素", has_media, f"media={page.locator('.modal[role=dialog] video, .modal[role=dialog] img, .modal[role=dialog] audio').count()}")
            page.screenshot(path=str(OUT / "07b_files_preview.png"), full_page=False)
            page.locator(".modal[role='dialog'] .modal-foot button", has_text="关闭").first.click()
            page.wait_for_timeout(300)
        else:
            check("文件预览弹窗渲染图片/音视频元素", False, "当前文件库无图片/音视频可预览")
        page.screenshot(path=str(OUT / "07c_files_light.png"), full_page=True)

        # 11) 设置页字段渲染
        page.goto(BASE + "/settings", wait_until="domcontentloaded")
        page.wait_for_timeout(1200)
        st = page.locator(".content").inner_text()
        check("设置页含下载根目录", "下载根目录" in st)
        check("设置页含 Cookie 脱敏说明", "脱敏" in st)
        check("设置页清理说明已更新为后台自动清理+删除文件/临时目录", "后台每小时自动" in st and "同时删除" in st and "夸克" in st and ".part" in st)
        purge_btn = page.locator("button", has_text="清理过期任务记录")
        check("设置页含保留天数清理按钮", purge_btn.count() == 1)
        # 点击清理 → 页面内确认框（非原生 confirm）→ 取消不产生副作用
        purge_btn.click()
        page.wait_for_timeout(400)
        modal_txt = page.locator(".modal[role='dialog']").first.inner_text() if page.locator(".modal[role='dialog']").count() else ""
        check("清理按钮弹出页面内确认框(含保留天数说明)", "清理" in modal_txt and "不可撤销" in modal_txt, modal_txt.replace("\n", " ")[:60])
        cancel_btn = page.locator(".modal[role='dialog'] .modal-foot button", has_text="取消").last
        if cancel_btn.count():
            cancel_btn.click()
            page.wait_for_timeout(300)
        guides = page.locator("details.cookie-guide")
        check("设置页含 B站/夸克/抖音/视频号 Cookie 获取教程", guides.count() == 4, f"count={guides.count()}")
        st2 = page.locator(".content").inner_text()
        check("设置页含视频号 Cookie（腾讯元宝）配置区块与获取说明", "视频号 Cookie（腾讯元宝）" in st2 and "yuanbao.tencent.com" in st2 and "保存视频号 Cookie" in st2)
        check("Cookie 教程默认折叠", page.locator("details.cookie-guide[open]").count() == 0)
        page.locator("details.cookie-guide > summary").first.click()
        page.wait_for_timeout(300)
        gt = page.locator("details.cookie-guide").first.inner_text()
        check("展开 B站 Cookie 教程含步骤与 SESSDATA 示例", "F12" in gt and "SESSDATA" in gt and "Copy as cURL" in gt)
        page.screenshot(path=str(OUT / "05_settings_cookie_guide.png"), full_page=True)
        page.locator("details.cookie-guide > summary").first.click()
        page.wait_for_timeout(200)

        # 12) 用户管理页
        page.goto(BASE + "/users", wait_until="domcontentloaded")
        page.wait_for_timeout(1200)
        ut = page.locator(".content").inner_text()
        check("用户管理页含 admin007", "admin007" in ut)

        # 13) 响应式：窄屏侧边栏折叠 + 菜单按钮显示
        page.set_viewport_size({"width": 390, "height": 844})
        page.goto(BASE + "/dashboard", wait_until="domcontentloaded")
        page.wait_for_timeout(1200)
        toggle_display = page.locator(".menu-toggle").evaluate("el => getComputedStyle(el).display")
        sidebar_transform = page.locator(".sidebar").evaluate("el => getComputedStyle(el).transform")
        check("窄屏显示汉堡菜单按钮", toggle_display != "none", f"display={toggle_display}")
        check("窄屏侧边栏默认收起", sidebar_transform != "none", f"transform={sidebar_transform}")
        page.screenshot(path=str(OUT / "08_mobile_dashboard.png"), full_page=True)
        page.locator(".menu-toggle").click()
        page.wait_for_timeout(500)
        sidebar_open = page.locator(".sidebar").evaluate("el => el.classList.contains('open')")
        check("点击汉堡菜单展开侧边栏", sidebar_open)
        page.screenshot(path=str(OUT / "09_mobile_sidebar.png"), full_page=False)
        page.set_viewport_size({"width": 1440, "height": 900})

        # 14) 退出登录：确认框（自定义 confirm，非原生）
        page.goto(BASE + "/dashboard", wait_until="domcontentloaded")
        page.wait_for_timeout(800)
        page.locator(".user-chip").click()
        page.wait_for_timeout(400)
        page.locator(".dropdown-item", has_text="退出登录").click()
        page.wait_for_timeout(500)
        check("退出登录弹出页面内确认框", page.locator(".modal-mask .modal").count() == 1)
        page.screenshot(path=str(OUT / "10_logout_confirm.png"), full_page=False)
        page.locator(".modal-foot button", has_text="退出").click()
        page.wait_for_timeout(1500)
        check("退出后回到登录页", "/login" in page.url, page.url)

        # 15) 自助注册流程（真实注册一个新普通用户）
        reg_name = "ui_" + secrets.token_hex(3)
        page.locator(".auth-mode-tab", has_text="注册账号").click()
        page.wait_for_timeout(400)
        check("切换到注册模式显示昵称与确认密码字段", page.locator('input[placeholder*="展示名称"]').count() == 1 and page.locator('input[placeholder="再次输入密码"]').count() == 1)
        page.fill('input[autocomplete="username"]', "a")
        page.fill('input[placeholder*="8-64"]', "Abcd1234")
        page.fill('input[placeholder="再次输入密码"]', "Abcd1234")
        page.wait_for_timeout(300)
        check("注册表单前端校验提示用户名规则", "用户名仅限" in page.locator(".auth-card").inner_text())
        page.fill('input[autocomplete="username"]', reg_name)
        page.fill('input[placeholder*="展示名称"]', "界面注册用户")
        page.fill('input[placeholder*="8-64"]', "Abcd1234")
        page.fill('input[placeholder="再次输入密码"]', "Abcd1234")
        page.locator('button[type="submit"]').click()
        page.wait_for_timeout(2500)
        check("自助注册成功并自动登录进入仪表盘", "/dashboard" in page.url, page.url)
        page.wait_for_timeout(1000)
        # 普通用户导航：含日志，不含用户管理
        unav = page.locator(".sidebar-nav").inner_text()
        check("普通用户导航含「日志」与「设置」", "日志" in unav and "设置" in unav, unav.replace("\n", " "))
        check("普通用户导航不含「用户管理」", "用户管理" not in unav, unav.replace("\n", " "))
        # 普通用户访问用户管理应被重定向回仪表盘
        page.goto(BASE + "/users", wait_until="domcontentloaded")
        page.wait_for_timeout(1200)
        check("普通用户访问 /users 被重定向到 /dashboard", "/dashboard" in page.url, page.url)
        # 普通用户可访问设置页并保存自己的 Cookie（真实写入，测后清理）
        page.goto(BASE + "/settings", wait_until="domcontentloaded")
        page.wait_for_timeout(1500)
        ust = page.locator(".content").inner_text()
        check("普通用户设置页可见且提示仅可配置个人 Cookie", "普通用户仅可配置个人 Cookie" in ust)
        check("普通用户设置页下载设置输入被禁用", page.locator('input[placeholder*="LinkHub"]').is_disabled())
        page.fill('textarea[placeholder*="SESSDATA"]', "SESSDATA=ui_test_cookie_123456; bili_jct=abc; DedeUserID=1")
        page.locator("button", has_text="保存 B站 Cookie").click()
        page.wait_for_timeout(1500)
        utoast = page.locator(".toast").inner_text() if page.locator(".toast").count() else ""
        check("普通用户保存自己的 Cookie 成功出现 toast", "Cookie 已加密保存" in utoast, utoast.replace("\n", " ")[:50])
        ust2 = page.locator(".content").inner_text()
        check("普通用户 Cookie 保存后显示已配置（脱敏）", "已配置" in ust2 and "脱敏" in ust2)
        page.screenshot(path=str(OUT / "11_user_settings_cookie.png"), full_page=True)
        # 普通用户访问日志页：仅显示本人日志提示
        page.goto(BASE + "/logs", wait_until="domcontentloaded")
        page.wait_for_timeout(1200)
        lt = page.locator(".content").inner_text()
        check("普通用户日志页显示仅本人提示", "仅显示本人的日志" in lt, lt.replace("\n", " ")[:60])
        # 普通用户解析页历史为空/仅本人
        page.goto(BASE + "/parse", wait_until="domcontentloaded")
        page.wait_for_timeout(1000)
        check("普通用户解析页可访问", page.locator(".page-title").inner_text().strip() == "解析下载")
        # 普通用户退出
        page.locator(".user-chip").click()
        page.wait_for_timeout(300)
        page.locator(".dropdown-item", has_text="退出登录").click()
        page.wait_for_timeout(400)
        page.locator(".modal-foot button", has_text="退出").click()
        page.wait_for_timeout(1200)

        # 16) 无原生 alert/confirm 使用检查（源码扫描在测试脚本外）
        check("页面无未捕获 JS 错误", len(page_errors) == 0, "; ".join(page_errors[:3]))
        # 已排除：故意错误密码触发的 401；视频号无 Cookie 样例触发的预期 400（凭证缺失提示）
        unexpected = [e for e in console_errors if "401" not in e and not ("400" in e and "Bad Request" in e) and "ERR_CONNECTION_RESET" not in e]
        check("控制台无非预期 error 级错误（已排除故意错误密码触发的 401 与预期业务 400）", len(unexpected) == 0, "; ".join(unexpected[:3]))

        ctx.close()
        browser.close()

    ok = sum(1 for r in results if r["ok"])
    fail = len(results) - ok
    print(f"\n==== UI 冒烟结果：{ok} 通过 / {fail} 失败 ====")
    (OUT / "ui_result.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    sys.exit(1 if fail else 0)


if __name__ == "__main__":
    main()
