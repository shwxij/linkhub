# 移动端横向溢出排查：找出超出视口宽度的元素
import json
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8000"
ADMIN_USER = "admin007"
ADMIN_PWD = "Wn3%Yb6^Th1*Jf5(Qs0)"

with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome", headless=True, args=["--no-sandbox"])
    ctx = b.new_context(viewport={"width": 390, "height": 844}, locale="zh-CN")
    page = ctx.new_page()
    page.goto(BASE + "/login", wait_until="domcontentloaded")
    page.wait_for_timeout(1200)
    page.fill('input[autocomplete="username"]', ADMIN_USER)
    page.fill('input[autocomplete="current-password"]', ADMIN_PWD)
    page.click('button[type="submit"]')
    page.wait_for_timeout(3000)

    for path in ["/dashboard", "/parse", "/tasks", "/files", "/logs", "/settings", "/users", "/profile"]:
        page.goto(BASE + path, wait_until="domcontentloaded")
        page.wait_for_timeout(1500)
        info = page.evaluate(
            """() => {
            const vw = document.documentElement.clientWidth;
            const sw = document.documentElement.scrollWidth;
            const bad = [];
            document.querySelectorAll('body *').forEach(el => {
                const r = el.getBoundingClientRect();
                if (r.width > 0 && r.right > vw + 1) {
                    // 只记录最外层导致溢出的元素
                    const parent = el.parentElement;
                    const pr = parent ? parent.getBoundingClientRect() : null;
                    if (!pr || pr.right <= vw + 1) {
                        bad.push({tag: el.tagName, cls: (el.className && el.className.toString ? el.className.toString() : '').slice(0,60), right: Math.round(r.right), width: Math.round(r.width)});
                    }
                }
            });
            return {vw, sw, bad: bad.slice(0, 12)};
        }"""
        )
        print(path, json.dumps(info, ensure_ascii=False))
    b.close()
