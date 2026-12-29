# 前端空数据状态与交互细节验证（Playwright 拦截接口返回空数据）
import json
import sys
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


EMPTY_DASH = {
    "code": 0,
    "msg": "success",
    "data": {
        "cards": {"total": 0, "downloading": 0, "completed": 0, "failed": 0, "active": 0, "usage": 0, "disk_free": 0},
        "trend_7d": [{"date": f"01-0{i}", "total": 0, "completed": 0} for i in range(1, 8)],
        "source_dist": [],
        "success_rate": None,
        "recent_tasks": [],
        "recent_parses": [],
        "recent_ops": [],
    },
}

with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome", headless=True, args=["--no-sandbox"])
    ctx = b.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
    page = ctx.new_page()
    page.goto(BASE + "/login", wait_until="domcontentloaded")
    page.wait_for_timeout(1000)
    page.fill('input[autocomplete="username"]', ADMIN_USER)
    page.fill('input[autocomplete="current-password"]', ADMIN_PWD)
    page.click('button[type="submit"]')
    page.wait_for_timeout(2500)

    # 拦截所有仪表盘/列表接口为空
    page.route("**/api/dashboard", lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps(EMPTY_DASH)))
    page.route("**/api/tasks?*", lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps({"code": 0, "msg": "ok", "data": {"total": 0, "items": []}})))
    page.route("**/api/files?*", lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps({"code": 0, "msg": "ok", "data": {"total": 0, "usage": 0, "items": []}})))
    page.route("**/api/logs/ops?*", lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps({"code": 0, "msg": "ok", "data": {"total": 0, "items": []}})))
    page.route("**/api/users?*", lambda route: route.fulfill(status=200, content_type="application/json", body=json.dumps({"code": 0, "msg": "ok", "data": {"total": 0, "items": []}})))

    # 仪表盘空数据：分母 0 成功率显示“暂无数据”
    page.goto(BASE + "/dashboard", wait_until="domcontentloaded")
    page.wait_for_timeout(1500)
    txt = page.locator(".content").inner_text()
    check("仪表盘空数据：趋势/来源/成功率均显示暂无数据", txt.count("暂无数据") >= 4, f"count={txt.count('暂无数据')}")
    check("仪表盘空数据：成功率卡片显示暂无数据", "成功率 暂无数据" in txt)
    page.screenshot(path=str(OUT / "11_dashboard_empty.png"), full_page=True)

    # 任务中心空状态
    page.goto(BASE + "/tasks", wait_until="domcontentloaded")
    page.wait_for_timeout(1300)
    t2 = page.locator(".content").inner_text()
    check("任务中心空状态显示提示", "暂无任务数据" in t2)
    page.screenshot(path=str(OUT / "12_tasks_empty.png"), full_page=True)

    # 文件库空状态
    page.goto(BASE + "/files", wait_until="domcontentloaded")
    page.wait_for_timeout(1300)
    t3 = page.locator(".content").inner_text()
    check("文件库空状态显示提示", "暂无文件" in t3)

    # 日志空状态
    page.goto(BASE + "/logs", wait_until="domcontentloaded")
    page.wait_for_timeout(1300)
    t4 = page.locator(".content").inner_text()
    check("日志空状态显示提示", "暂无操作日志" in t4)

    # 解除拦截
    page.unroute("**/api/tasks?*")
    page.unroute("**/api/files?*")
    page.unroute("**/api/users?*")
    page.unroute("**/api/logs/ops?*")
    page.unroute("**/api/dashboard")

    # 分页与筛选交互（真实数据）
    page.goto(BASE + "/tasks", wait_until="domcontentloaded")
    page.wait_for_timeout(1500)
    tabs = page.locator(".tabs .tab")
    tabs.nth(4).click()  # 已完成
    page.wait_for_timeout(1200)
    body = page.locator(".content").inner_text()
    rows = page.locator("table.table tbody tr").count()
    check("任务中心按状态页签筛选（已完成）", rows >= 1, f"rows={rows}")
    # 搜索一个不存在的关键字 -> 空状态
    page.fill(".w-search", "不存在的任务关键字zzz")
    page.keyboard.press("Enter")
    page.wait_for_timeout(1200)
    check("任务中心搜索无结果显示空状态", "暂无任务数据" in page.locator(".content").inner_text())
    page.locator("button", has_text="重置").click()
    page.wait_for_timeout(1200)

    # 导出下拉（CSV）真实触发下载
    with page.expect_download(timeout=20000) as dl:
        page.locator("button", has_text="导出").click()
        page.wait_for_timeout(400)
        page.locator(".dropdown-item", has_text="导出 CSV").click()
    download = dl.value
    fname = download.suggested_filename
    check("任务中心导出 CSV 触发浏览器下载", fname.endswith(".csv"), fname)
    page.wait_for_timeout(800)

    # toast 提示渲染（导出成功）
    check("操作后出现页面内 toast 提示", page.locator(".toast").count() >= 1)

    # 主题切换后 toast 可读性（截图）
    page.locator('button[title*="深色"]').click()
    page.wait_for_timeout(600)
    page.screenshot(path=str(OUT / "13_tasks_dark.png"), full_page=True)
    page.locator('button[title*="浅色"]').click()
    page.wait_for_timeout(400)

    # 设置页保存校验（必填/范围）
    page.goto(BASE + "/settings", wait_until="domcontentloaded")
    page.wait_for_timeout(1200)
    # 把最大并发数改成 99（超出 1-10）：定位「最大并发任务数」字段的输入框
    conc = page.locator('.field:has(label:has-text("最大并发任务数")) input')
    conc.fill("99")
    page.locator("button", has_text="保存下载设置").click()
    page.wait_for_timeout(700)
    toast_txt = page.locator(".toast").last.inner_text() if page.locator(".toast").count() else ""
    check("设置页并发数越界被页面内校验拦截", "1-10" in toast_txt and "已保存" not in toast_txt, toast_txt[:80])
    # 恢复为合法值 2，并验证真实保存成功
    conc.fill("2")
    page.locator("button", has_text="保存下载设置").click()
    page.wait_for_timeout(1200)
    toast2 = page.locator(".toast").last.inner_text() if page.locator(".toast").count() else ""
    check("设置页合法值保存成功", "已保存" in toast2, toast2[:80])

    b.close()

ok = sum(1 for r in results if r["ok"])
fail = len(results) - ok
print(f"\n==== 空状态与交互验证：{ok} 通过 / {fail} 失败 ====")
(OUT / "ui_empty_result.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
sys.exit(1 if fail else 0)
