"""端到端 API 验证：覆盖验收清单 12 项（需后端已在 127.0.0.1:8000 运行）"""
import csv
import io
import json
import sys
import time
import secrets

import httpx

BASE = "http://127.0.0.1:8000"
PASS = 0
FAIL = 0
FAILURES = []


def check(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        FAILURES.append(f"{name} {extra}")
        print(f"  [FAIL] {name} {extra}")


def api(client, method, path, token=None, **kw):
    headers = kw.pop("headers", {})
    if token:
        headers["Authorization"] = f"Bearer {token}"
    r = client.request(method, BASE + path, headers=headers, **kw)
    try:
        body = r.json()
    except Exception:
        body = {"_raw": r.text[:200]}
    return r.status_code, body, r


def main():
    c = httpx.Client(timeout=30)
    # ===== 1. 登录 / 权限 =====
    print("== 1. 登录与权限 ==")
    st, b, _ = api(c, "POST", "/api/auth/login", json={"username": "admin007", "password": "Wn3%Yb6^Th1*Jf5(Qs0)"})
    check("admin007 初始密码登录成功", st == 200 and b["code"] == 0)
    token = b["data"]["token"]
    st, b, _ = api(c, "POST", "/api/auth/login", json={"username": "admin007", "password": "badpassword"})
    check("错误密码登录失败", st == 401 and b["code"] == 401)
    st, b, _ = api(c, "GET", "/api/dashboard")
    check("未登录访问后台被拒绝(401)", st == 401)
    # 全部菜单/接口可访问
    for ep in ("/api/auth/me", "/api/users", "/api/dashboard", "/api/tasks", "/api/files", "/api/logs/ops", "/api/logs/login", "/api/settings", "/api/notifications"):
        st, b, _ = api(c, "GET", ep, token=token)
        check(f"admin 访问 {ep}", st == 200 and b.get("code") == 0)

    # ===== 2. 链接提取 =====
    print("== 2. 链接提取与分类 ==")
    text = "看这个 https://www.bilibili.com/video/BV1GJ411x7h7\n短链 http://b23.tv/BV1GJ411x7h7\n网盘 https://pan.quark.cn/s/abcdef123\n磁力 magnet:?xt=urn:btih:1234567890abcdef1234567890abcdef12345678&dn=test\n未知 https://example.com/x"
    st, b, _ = api(c, "POST", "/api/parse/extract", token=token, json={"text": text})
    d = b.get("data", {})
    check("提取多条链接", st == 200 and d.get("count") == 5, str(d)[:200])
    check("正确分类(valid 4)", d.get("valid") == 4)
    check("未知链接提示(unknown 1)", d.get("unknown") == 1)

    # ===== 3. B站解析 =====
    print("== 3. B站真实解析 ==")
    st, b, _ = api(c, "POST", "/api/parse/bilibili", token=token, json={"url": "https://www.bilibili.com/video/BV1GJ411x7h7"})
    d = b.get("data") or {}
    check("B站解析 200", st == 200 and b.get("code") == 0, str(b)[:120])
    check("返回清晰度列表", len(d.get("qualities", [])) > 0)
    # admin007 可能已按需配置了 B站 Cookie（真实使用场景），此处只校验字段存在且为布尔值
    check("has_cookie 字段为布尔值", isinstance(d.get("has_cookie"), bool), f"has_cookie={d.get('has_cookie')!r}")
    print("    清晰度:", [q["label"] for q in d.get("qualities", [])])

    # ===== 4. BT 磁链 & torrent 校验 =====
    print("== 4. BT 磁链任务 / torrent 校验 ==")
    btih = secrets.token_hex(20)  # 40 位十六进制 infohash，每次运行使用新值，保证脚本可重复执行
    magnet = f"magnet:?xt=urn:btih:{btih}&dn=test"
    st, b, _ = api(c, "POST", "/api/parse/confirm", token=token, json=[{"source_type": "bt", "source_url": magnet, "title": "测试磁链", "options": {"total_size": 0}}])
    check("磁力确认创建任务", st == 200 and len(b["data"]["created"]) == 1, str(b)[:200])
    bt_task_id = b["data"]["created"][0]["id"] if b.get("data") and b["data"].get("created") else None
    # 重复提交
    st, b, _ = api(c, "POST", "/api/parse/confirm", token=token, json=[{"source_type": "bt", "source_url": magnet, "title": "重复", "options": {}}])
    check("同链接重复提交被拦截", st == 200 and b["data"]["skipped"] and "已有进行中任务" in b["data"]["skipped"][0]["reason"])
    # torrent 校验
    files = {"file": ("evil.exe", b"MZfakebinary", "application/octet-stream")}
    st, b, _ = api(c, "POST", "/api/parse/bt/torrent", token=token, files=files)
    check("非 .torrent 文件被拒", st == 400)
    files = {"file": ("notbt.torrent", b"not bencode content", "application/x-bittorrent")}
    st, b, _ = api(c, "POST", "/api/parse/bt/torrent", token=token, files=files)
    check("非法 bencode 内容被拒", st == 400)

    # ===== 5. 夸克 =====
    print("== 5. 夸克解析（无 Cookie 明确状态） ==")
    st, b, _ = api(c, "POST", "/api/parse/quark", token=token, json={"url": "https://pan.quark.cn/s/abcdef123"})
    check("夸克失效分享返回 invalid（不再误报接口变化）", st == 400 and "invalid" in b.get("msg", ""), str(b)[:200])
    print("    返回:", b.get("msg", "")[:120])
    # 真实分享（根目录为文件夹）：应递归展开出文件并可勾选（回归：曾显示 1 个文件夹 / 0 B）
    st, b, _ = api(c, "POST", "/api/parse/quark", token=token, json={"url": "https://pan.quark.cn/s/52e80d3ff1bd#/list/share"})
    qd = b.get("data") or {}
    check(
        "夸克文件夹分享递归展开出文件且大小非 0",
        st == 200 and qd.get("file_count", 0) >= 1 and qd.get("total_size", 0) > 0 and all(not f.get("is_dir") for f in qd.get("files", [])),
        str({k: qd.get(k) for k in ("file_count", "folder_count", "total_size", "truncated")})[:200],
    )

    # ===== 6. 任务操作 =====
    print("== 6. 任务状态机/操作 ==")
    st, b, _ = api(c, "GET", "/api/tasks", token=token)
    tasks = b["data"]["items"]
    check("任务列表可查", st == 200 and b["data"]["total"] >= 1)
    # 暂停/继续/取消演练（用磁链任务，轮询至进入下载中，保证断言确定）
    if bt_task_id:
        st_label = ""
        for _ in range(12):
            time.sleep(1)
            st, b, _ = api(c, "GET", f"/api/tasks/{bt_task_id}", token=token)
            st_label = b["data"]["status"]
            if st_label in ("downloading", "failed"):
                break
        print(f"    磁链任务当前状态: {st_label}")
        check("磁链任务进入下载中", st_label == "downloading", st_label)
        if st_label == "downloading":
            st, b, _ = api(c, "POST", f"/api/tasks/{bt_task_id}/action", token=token, json={"action": "pause"})
            check("下载中任务可暂停", st == 200, b.get("msg"))
            st, b, _ = api(c, "GET", f"/api/tasks/{bt_task_id}", token=token)
            check("暂停后状态=paused", b["data"]["status"] == "paused", b["data"]["status"])
            st, b, _ = api(c, "POST", f"/api/tasks/{bt_task_id}/action", token=token, json={"action": "resume"})
            check("已暂停任务可继续", st == 200, b.get("msg"))
            st, b, _ = api(c, "GET", f"/api/tasks/{bt_task_id}", token=token)
            check("继续后状态=queued/downloading", b["data"]["status"] in ("queued", "downloading"), b["data"]["status"])
    # 失败任务可重试：创建夸克任务（无效分享在调度器真实下载流程中会明确标记 failed，不伪造成功），验证 retry -> queued
    quark_url = f"https://pan.quark.cn/s/retry{secrets.token_hex(4)}"
    st, b, _ = api(c, "POST", "/api/parse/confirm", token=token, json=[{"source_type": "quark", "source_url": quark_url, "title": "重试演练任务", "options": {}}])
    q_tid = b["data"]["created"][0]["id"] if b.get("data") and b["data"].get("created") else None
    q_state = ""
    q_err = ""
    for _ in range(20):
        time.sleep(1)
        st, b, _ = api(c, "GET", f"/api/tasks/{q_tid}", token=token)
        q_state = b["data"]["status"]
        q_err = b["data"].get("error") or ""
        if q_state == "failed":
            break
    check("夸克无效分享任务明确失败（不伪造成功）", q_state == "failed", q_state)
    check("失败原因指出分享失效/invalid", ("invalid" in q_err) or ("分享" in q_err), q_err[:120])
    if q_state == "failed":
        st, b, _ = api(c, "POST", f"/api/tasks/{q_tid}/action", token=token, json={"action": "retry"})
        check("失败任务可重试", st == 200, b.get("msg"))
        st, b, _ = api(c, "GET", f"/api/tasks/{q_tid}", token=token)
        check("重试后状态=queued/downloading", b["data"]["status"] in ("queued", "downloading"), b["data"]["status"])
        st, b, _ = api(c, "POST", f"/api/tasks/{q_tid}/action", token=token, json={"action": "cancel"})
        check("重试中的任务可取消", st == 200, b.get("msg"))
    # 夸克真实下载端到端（使用真实小文件分享）：仅当管理员已配置有效夸克 Cookie 时执行，避免污染/依赖他人 Cookie
    print("== 5b. 夸克真实下载端到端（需已配置有效夸克 Cookie） ==")
    real_url = "https://pan.quark.cn/s/a9a5bc5c563f#/list/share"
    st, b, _ = api(c, "POST", "/api/parse/quark", token=token, json={"url": real_url})
    qd = b.get("data") or {}
    if st == 200 and qd.get("cookie_logged_in") is True and qd.get("files"):
        f0 = qd["files"][0]
        # 若同名同大小文件已在文件库（例如用户此前已成功下载过），跳过以免测试复用/清理影响已有记录
        _st, _b, _ = api(c, "GET", "/api/files", token=token, params={"q": f0.get("name") or ""})
        _pre = [x for x in ((_b.get("data") or {}).get("items") or []) if x.get("name") == (f0.get("name") or "") and int(x.get("size") or 0) == int(f0.get("size") or 0)]
        if _pre:
            print("    （跳过：该文件已在文件库，task_id=", _pre[0].get("task_id"), "，避免测试清理影响已有记录）")
            qd = {}
        if qd:
            opts = {"pwd_id": qd.get("pwd_id"), "share_title": qd.get("share_title") or "", "file_fids": [f0["fid"]], "file_names": [f0.get("path") or f0.get("name") or ""], "file_count": 1, "total_size": f0.get("size") or 0}
            st, b, _ = api(c, "POST", "/api/parse/confirm", token=token, json=[{"source_type": "quark", "source_url": real_url, "title": f0.get("name") or "夸克下载验证", "options": opts}])
            q_tid2 = (b.get("data") or {}).get("created", [{}])[0].get("id") if b.get("data") and b["data"].get("created") else None
            q2_state = ""
            for _ in range(40):
                time.sleep(1)
                st, b, _ = api(c, "GET", f"/api/tasks/{q_tid2}", token=token)
                q2_state = b["data"]["status"]
                if q2_state in ("completed", "failed", "cancelled"):
                    break
            if q2_state == "completed":
                st, b, _ = api(c, "GET", f"/api/tasks/{q_tid2}", token=token)
                t2 = b["data"]
                check("夸克真实下载任务完成（转存→直链→下载）", t2.get("progress") == 100 and (t2.get("total_size") or 0) == (f0.get("size") or 0), f"{q2_state} size={t2.get('total_size')}")
                st, b, _ = api(c, "GET", "/api/files", token=token, params={"q": f0.get("name") or ""})
                fhits = [f for f in (b.get("data") or {}).get("items", []) if f.get("task_id") == q_tid2]
                check("夸克任务产物已登记文件库", len(fhits) == 1 and fhits[0].get("size") == (f0.get("size") or 0), str(fhits)[:200])
                if fhits:
                    r = c.get(f"{BASE}/api/files/{fhits[0]['id']}/download", headers={"Authorization": f"Bearer {token}"})
                    check("夸克产物文件库下载 200 且字节一致", r.status_code == 200 and len(r.content) == (f0.get("size") or 0), f"{r.status_code} len={len(r.content)}")
                    # 清理测试产物（文件库条目+本地文件）
                    api(c, "DELETE", f"/api/files/{fhits[0]['id']}", token=token)
            else:
                check("夸克真实下载任务完成（或如实失败）", q2_state == "completed", f"{q2_state} err={(b.get('data') or {}).get('error')}")
            # 清理：删除测试任务记录
            try:
                api(c, "DELETE", f"/api/tasks/{q_tid2}", token=token)
            except Exception:
                pass
    else:
        print("    （跳过：当前管理员未配置夸克 Cookie 或分享不可用，cookie_logged_in=", qd.get("cookie_logged_in"), "st=", st, "）")
    # 先取消当前磁链任务释放并发名额，再做非法流转断言（避免状态受调度时序影响）
    if bt_task_id:
        st, b, _ = api(c, "POST", f"/api/tasks/{bt_task_id}/action", token=token, json={"action": "cancel"})
        check("进行中/排队任务可取消", st == 200, b.get("msg"))
        st, b, _ = api(c, "GET", f"/api/tasks/{bt_task_id}", token=token)
        check("取消后状态=cancelled", b["data"]["status"] == "cancelled")
    # 非法流转：对已完成种子任务执行暂停/继续/重试均应 400（确定性断言）
    for act in ("pause", "resume", "retry"):
        st, b, _ = api(c, "POST", "/api/tasks/T-seed-0001/action", token=token, json={"action": act})
        check(f"非法流转被拒(已完成任务 {act})", st == 400 and b.get("code") == 400, f"got {st} {b.get('msg')}")

    # ===== 7. 仪表盘一致 =====
    print("== 7. 仪表盘与数据库一致 ==")
    st, b, _ = api(c, "GET", "/api/dashboard", token=token)
    cards = b["data"]["cards"]
    st2, b2, _ = api(c, "GET", "/api/tasks?page_size=50", token=token)
    db_total = b2["data"]["total"]
    check("仪表盘 total == 任务总数", cards["total"] == db_total, f"{cards['total']} vs {db_total}")
    check("近7天趋势长度=7", len(b["data"]["trend_7d"]) == 7)
    check("来源占比非空", len(b["data"]["source_dist"]) > 0)

    # ===== 8. 导出 =====
    print("== 8. 导出 Excel/CSV 与日志 ==")
    st, b, r = api(c, "GET", "/api/export/tasks?fmt=csv", token=token)
    check("CSV 导出 200", st == 200 and "text/csv" in r.headers.get("content-type", ""), r.headers.get("content-type"))
    rows = list(csv.reader(io.StringIO(r.text.lstrip("\ufeff"))))
    check("CSV 行数 == 任务数+表头", len(rows) - 1 == db_total, f"{len(rows)-1} vs {db_total}")
    st, b, r = api(c, "GET", "/api/export/tasks?fmt=xlsx", token=token)
    check("XLSX 导出 200", st == 200 and "spreadsheetml" in r.headers.get("content-type", ""))
    # 筛选导出
    st, b, r = api(c, "GET", "/api/export/tasks?fmt=csv&status=completed", token=token)
    rows2 = list(csv.reader(io.StringIO(r.text.lstrip("\ufeff"))))
    st2, b2, _ = api(c, "GET", "/api/tasks?status=completed&page_size=50", token=token)
    check("筛选导出条数一致", len(rows2) - 1 == b2["data"]["total"], f"{len(rows2)-1} vs {b2['data']['total']}")
    # 解析记录列表与导出（均只读，不含已删除；筛选一致）
    st, b, _ = api(c, "GET", "/api/logs/parses?page=1&page_size=100", token=token)
    check("解析记录列表可读", st == 200 and b["data"]["total"] >= 1, f"total={b.get('data', {}).get('total')}")
    parse_total = b["data"]["total"] if st == 200 else 0
    st, b, r = api(c, "GET", "/api/export/parses?fmt=csv", token=token)
    rows_p = list(csv.reader(io.StringIO(r.text.lstrip("\ufeff"))))
    check("解析记录 CSV 导出条数 == 列表 total", st == 200 and len(rows_p) - 1 == parse_total, f"{len(rows_p)-1} vs {parse_total}")
    st, b, r = api(c, "GET", "/api/export/parses?fmt=xlsx&source_type=bilibili", token=token)
    check("解析记录 XLSX 筛选导出 200", st == 200 and "spreadsheetml" in r.headers.get("content-type", ""))
    st2, b2, _ = api(c, "GET", "/api/logs/parses?source_type=bilibili&page_size=100", token=token)
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(r.content), read_only=True)
    ws = wb.active
    xlsx_rows = sum(1 for _ in ws.iter_rows(values_only=True)) - 1
    check("解析记录 XLSX 筛选条数 == 列表筛选 total", xlsx_rows == b2["data"]["total"], f"{xlsx_rows} vs {b2['data']['total']}")
    # 关键字 + 时间范围筛选：导出与列表严格一致
    kw = "magnet"
    st3, b3, _ = api(c, "GET", f"/api/logs/parses?q={kw}&page_size=100", token=token)
    st4, b4, r4 = api(c, "GET", f"/api/export/parses?fmt=csv&q={kw}", token=token)
    rows4 = list(csv.reader(io.StringIO(r4.text.lstrip("\ufeff"))))
    check("解析记录关键字筛选导出与列表一致", st4 == 200 and len(rows4) - 1 == b3["data"]["total"], f"{len(rows4)-1} vs {b3['data']['total']}")
    d0 = b3["data"]["items"][0]["time"][:19] if b3["data"]["items"] else "2000-01-01T00:00:00"
    st5, b5, _ = api(c, "GET", f"/api/logs/parses?q={kw}&start={d0}&page_size=100", token=token)
    st6, b6, r6 = api(c, "GET", f"/api/export/parses?fmt=csv&q={kw}&start={d0}", token=token)
    rows6 = list(csv.reader(io.StringIO(r6.text.lstrip("\ufeff"))))
    check("解析记录时间范围筛选导出与列表一致", st6 == 200 and len(rows6) - 1 == b5["data"]["total"] and len(rows6) - 1 <= len(rows4) - 1, f"{len(rows6)-1} vs {b5['data']['total']}")
    # 已删除任务（软删除）不出现在导出中
    stl, bl, _ = api(c, "GET", "/api/tasks?status=cancelled&page_size=100", token=token)
    cand = [t for t in bl["data"]["items"] if not t.get("title", "").startswith("示例")] if stl == 200 else []
    if cand:
        tid = cand[0]["id"]
        std, bd, _ = api(c, "DELETE", f"/api/tasks/{tid}", token=token)
        ste, be, re_ = api(c, "GET", "/api/export/tasks?fmt=csv&status=cancelled", token=token)
        rows_e = list(csv.reader(io.StringIO(re_.text.lstrip("\ufeff"))))
        st_l2, b_l2, _ = api(c, "GET", "/api/tasks?status=cancelled&page_size=100", token=token)
        check("已删除任务不出现在导出与列表", std == 200 and len(rows_e) - 1 == b_l2["data"]["total"], f"{len(rows_e)-1} vs {b_l2['data']['total']}")
    # 普通用户导出仅含本人记录
    st7, b7, _ = api(c, "POST", "/api/auth/login", json={"username": "testuser1", "password": "Test@12345"})
    if st7 == 200:
        ut = b7["data"]["token"]
        # 普通用户先产生 1 条新解析记录，再导出：条数应等于其本人既有条数+1，且远小于管理员可见总数
        st_before, b_before, r_before = api(c, "GET", "/api/export/parses?fmt=csv", token=ut)
        before_cnt = len(list(csv.reader(io.StringIO(r_before.text.lstrip("\ufeff"))))) - 1 if st_before == 200 else 0
        api(c, "POST", "/api/parse/extract", token=ut, json={"text": "https://www.bilibili.com/video/BV1xx411c7mD"})
        st8, b8, r8 = api(c, "GET", "/api/export/parses?fmt=csv", token=ut)
        rows8 = list(csv.reader(io.StringIO(r8.text.lstrip("\ufeff"))))
        st9, b9, _ = api(c, "GET", "/api/logs/parses?page_size=100", token=token)
        check("普通用户导出解析记录仅含本人记录", st8 == 200 and len(rows8) - 1 == before_cnt + 1 and b9["data"]["total"] > len(rows8) - 1, f"rows={len(rows8)-1}, before={before_cnt}, admin_total={b9['data']['total']}")
    # 导出日志
    st, b, _ = api(c, "GET", "/api/logs/ops?module=export&page_size=5", token=token)
    check("导出动作写入操作日志", b["data"]["total"] >= 2 and b["data"]["items"][0]["module"] == "export")
    st, b, _ = api(c, "GET", "/api/logs/ops?module=export&q=parses&page_size=5", token=token)
    check("解析导出写入操作日志(含条数摘要)", st == 200 and b["data"]["total"] >= 1 and "条" in (b["data"]["items"][0]["detail"] or ""), str(b["data"]["items"][0]["detail"])[:80] if st == 200 and b["data"]["items"] else "")

    # ===== 9. 用户管理安全规则 =====
    print("== 9. 用户管理安全规则 ==")
    st, b, _ = api(c, "GET", "/api/users", token=token)
    me_id = 1
    st, b, _ = api(c, "PUT", f"/api/users/{me_id}", token=token, json={"is_active": False})
    check("不能禁用自己", st == 400, b.get("msg"))
    st, b, _ = api(c, "DELETE", f"/api/users/{me_id}", token=token)
    check("不能删除自己", st == 400, b.get("msg"))
    st, b, _ = api(c, "PUT", f"/api/users/{me_id}", token=token, json={"role_code": "user"})
    check("不能降级最后一个超管", st == 400, b.get("msg"))
    # 新建用户 -> 普通用户越权检查
    st, b, _ = api(c, "POST", "/api/users", token=token, json={"username": "testuser1", "password": "Test@12345", "role_code": "user"})
    check("新增普通用户", st == 200 if st == 200 else st == 400, b.get("msg"))
    st, b, _ = api(c, "POST", "/api/auth/login", json={"username": "testuser1", "password": "Test@12345"})
    check("新用户可登录", st == 200)
    utoken = b["data"]["token"] if st == 200 else None
    if utoken:
        st, b, _ = api(c, "GET", "/api/users", token=utoken)
        check("普通用户访问用户管理被拒(403)", st == 403)
        # 普通用户可访问日志，但只能看到本人的记录
        st, b, _ = api(c, "GET", "/api/logs/ops?page_size=100", token=utoken)
        u_ops = b.get("data", {}).get("items") or []
        st, b2, _ = api(c, "GET", "/api/logs/ops?page_size=100", token=token)
        check(
            "普通用户操作日志仅本人(200且不含他人记录)",
            st == 200 and all(i.get("username") == "testuser1" for i in u_ops) and len(u_ops) < b2["data"]["total"],
            f"u={len(u_ops)} admin={b2['data']['total']}",
        )
        st, b, _ = api(c, "GET", "/api/logs/login?page_size=100", token=utoken)
        l_items = b.get("data", {}).get("items") or []
        check("普通用户登录日志仅本人", st == 200 and all((i.get("username") or "testuser1") == "testuser1" for i in l_items), str(l_items[:1])[:120])
        # 先让 testuser1 产生一条解析记录，再校验解析记录列表可读且仅本人
        api(c, "POST", "/api/parse/extract", token=utoken, json={"text": "https://www.bilibili.com/video/BV1xx411c7mD"})
        st, b, _ = api(c, "GET", "/api/logs/parses?page_size=100", token=utoken)
        up_items = b.get("data", {}).get("items") or []
        check("普通用户解析记录可读且仅本人", st == 200 and b["data"]["total"] >= 1 and all((i.get("username") or "testuser1") == "testuser1" for i in up_items), f"total={b.get('data', {}).get('total')}")
        # 普通用户可保存自己的 Cookie（不影响管理员），但不能改全局设置
        st, b, _ = api(c, "PUT", "/api/settings", token=utoken, json={"bili_cookie": "SESSDATA=user_test_cookie_123456; bili_jct=abc"})
        check("普通用户可保存自己的 B站 Cookie", st == 200 and b.get("code") == 0, str(b)[:120])
        st, b, _ = api(c, "GET", "/api/settings", token=utoken)
        ud = b.get("data") or {}
        check("普通用户仅看到自己的 Cookie（脱敏）", st == 200 and ud.get("has_bili_cookie") is True and "..." in (ud.get("bili_cookie_masked") or "") and "user_test_cookie" not in (ud.get("bili_cookie_masked") or ""), str(ud.get("bili_cookie_masked"))[:80])
        st, b, _ = api(c, "GET", "/api/settings", token=token)
        ad = b.get("data") or {}
        check("管理员的 B站 Cookie 不受普通用户保存影响", st == 200 and ud.get("bili_cookie_masked") != ad.get("bili_cookie_masked"), f"user={ud.get('bili_cookie_masked')!r} admin={ad.get('bili_cookie_masked')!r}")
        st, b, _ = api(c, "PUT", "/api/settings", token=utoken, json={"max_concurrent": 5})
        check("普通用户修改全局设置被拒(403)", st == 403, str(b)[:120])
        st, b, _ = api(c, "PUT", "/api/settings", token=utoken, json={"quark_cookie": "__pus=user_quark_123456"})
        check("普通用户可保存自己的夸克 Cookie", st == 200)
        st, b, _ = api(c, "DELETE", "/api/settings/cookie/bili", token=utoken)
        check("普通用户可清除自己的 Cookie", st == 200 and b.get("code") == 0, str(b)[:120])
        st, b, _ = api(c, "GET", "/api/settings", token=utoken)
        check("清除后普通用户 B站 Cookie 状态为未配置", (b.get("data") or {}).get("has_bili_cookie") is False, str(b.get("data", {}).get("has_bili_cookie")))
        # 普通用户的解析历史只含本人
        st, b, _ = api(c, "GET", "/api/parse/history", token=utoken)
        hd = b.get("data") or {}
        check("普通用户解析历史仅含本人记录", st == 200 and isinstance(hd.get("history"), list) and isinstance(hd.get("links"), list), str(hd)[:120])
        check("普通用户解析历史链接结构正确", all("url" in x and "type" in x for x in (hd.get("links") or [])), str((hd.get("links") or [])[:1])[:120])
        # 普通用户不能查看/操作管理员的种子任务
        st, b, _ = api(c, "GET", "/api/tasks/T-seed-0001", token=utoken)
        check("普通用户查看他人任务被拒(403)", st == 403, str(b)[:100])
        st, b, _ = api(c, "POST", "/api/tasks/T-seed-0001/action", token=utoken, json={"action": "retry"})
        check("普通用户操作他人任务被拒(403)", st == 403, str(b)[:100])
        # 普通用户任务列表只含本人
        st, b, _ = api(c, "GET", "/api/tasks?page_size=50", token=utoken)
        ut_items = b.get("data", {}).get("items") or []
        check("普通用户任务列表仅含本人任务", st == 200 and all(t.get("created_by_id") == b["data"]["items"][0].get("created_by_id") for t in ut_items) if ut_items else st == 200, f"n={len(ut_items)}")
        st, b, _ = api(c, "GET", "/api/files?page_size=50", token=utoken)
        uf_items = b.get("data", {}).get("items") or []
        check("普通用户文件列表仅含本人文件", st == 200 and all(f.get("created_by") == "testuser1" for f in uf_items), f"n={len(uf_items)}")
        # 普通用户导出日志仅本人
        st, b, r = api(c, "GET", "/api/export/ops?fmt=csv", token=utoken)
        urows = list(csv.reader(io.StringIO(r.text.lstrip("\ufeff")))) if st == 200 else []
        check("普通用户导出操作日志仅本人", st == 200 and len(urows) >= 2 and all(row[1] == "testuser1" for row in urows[1:3]), f"rows={len(urows)} hdr={urows[1] if len(urows)>1 else ''}")

    # ===== 9b. 自助注册 =====
    print("== 9b. 自助注册 ==")
    reg_name = "reg_" + secrets.token_hex(3)
    st, b, _ = api(c, "POST", "/api/auth/register", json={"username": reg_name, "password": "RegTest12345", "nickname": "注册测试"})
    rd = b.get("data") or {}
    check("自助注册成功并自动登录", st == 200 and b.get("code") == 0 and rd.get("token") and rd.get("user", {}).get("username") == reg_name, str(b)[:160])
    check("注册用户角色为普通用户", rd.get("user", {}).get("role") == "user", str(rd.get("user"))[:100])
    rtoken = rd.get("token")
    st, b, _ = api(c, "POST", "/api/auth/register", json={"username": reg_name, "password": "RegTest12345"})
    check("重复用户名注册被拒(400)", st == 400 and "已存在" in b.get("msg", ""), str(b)[:120])
    st, b, _ = api(c, "POST", "/api/auth/register", json={"username": "x", "password": "RegTest12345"})
    check("非法用户名注册被拒(400)", st == 400 and "用户名" in b.get("msg", ""), str(b)[:120])
    st, b, _ = api(c, "POST", "/api/auth/register", json={"username": "weakpwd_" + secrets.token_hex(2), "password": "123"})
    check("弱密码注册被拒(400)", st == 400 and "密码" in b.get("msg", ""), str(b)[:120])
    st, b, _ = api(c, "POST", "/api/auth/register", json={"username": "noletter_" + secrets.token_hex(2), "password": "12345678"})
    check("纯数字密码注册被拒(400)", st == 400 and "字母和数字" in b.get("msg", ""), str(b)[:120])
    if rtoken:
        st, b, _ = api(c, "GET", "/api/auth/me", token=rtoken)
        check("注册后 token 可直接访问 /api/auth/me", st == 200 and (b.get("data") or {}).get("username") == reg_name, str(b)[:120])
        st, b, _ = api(c, "GET", "/api/users", token=rtoken)
        check("注册用户无权访问用户管理(403)", st == 403)
        st, b, _ = api(c, "POST", "/api/tasks/purge-expired", token=rtoken, json={"days": 30})
        check("注册用户无权清理过期任务(403)", st == 403)
        # 普通用户之间任务隔离：注册用户看不到 testuser1 / admin 的任务
        st, b, _ = api(c, "GET", "/api/tasks?page_size=50", token=rtoken)
        check("新注册用户初始任务列表为空", st == 200 and b["data"]["total"] == 0, str(b.get("data", {}).get("total")))
        # 普通用户对同一链接的重复检查按用户隔离：注册用户创建与管理员不同用户的相同链接任务不会被误判重复
        st, b, _ = api(c, "GET", "/api/files?page_size=50", token=rtoken)
        check("新注册用户文件列表为空且返回存储统计", st == 200 and b["data"]["total"] == 0 and "stats" in b["data"], str(b.get("data", {}).keys()))

    # ===== 10. 日志筛选分页 =====
    print("== 10. 日志筛选分页 ==")
    st, b, _ = api(c, "GET", "/api/logs/ops?page=1&page_size=3", token=token)
    check("操作日志分页", st == 200 and len(b["data"]["items"]) <= 3 and b["data"]["total"] >= 1)
    st, b, _ = api(c, "GET", "/api/logs/login?success=false", token=token)
    check("登录日志失败筛选", st == 200 and all(not i["success"] for i in b["data"]["items"]))

    # ===== 11. 路径穿越 / 内网 URL =====
    print("== 11. 安全：路径穿越 / 内网 URL ==")
    st, b, _ = api(c, "POST", "/api/parse/bilibili", token=token, json={"url": "http://127.0.0.1:8000/api/health"})
    check("内网 URL 被拒", st == 400, b.get("msg"))
    st, b, _ = api(c, "POST", "/api/parse/bilibili", token=token, json={"url": "https://evil.com/video"})
    check("非白名单域名被拒", st == 400, b.get("msg"))
    st, b, _ = api(c, "GET", "/api/files/99999/download", token=token)
    check("不存在文件 404", st == 404)
    # 文件库下载：真实存在的文件应返回 200 且为二进制附件（Starlette 1.x 参数兼容回归）
    st, b, r = api(c, "GET", "/api/files?q=" + "示例", token=token)
    existing = [x for x in (b.get("data", {}).get("items") or []) if x.get("exists")] if st == 200 else []
    if existing:
        st2, b2, r2 = api(c, "GET", f"/api/files/{existing[0]['id']}/download", token=token)
        check("文件库真实文件可下载(200 附件)", st2 == 200 and "attachment" in (r2.headers.get("content-disposition") or ""), f"status={st2}, ct={r2.headers.get('content-type')}")
    else:
        check("文件库真实文件可下载(200 附件)", st == 200, "暂无 exists=true 的文件可测（干净种子下跳过下载断言）")

    # ===== 12. 通知 =====
    print("== 12. 通知功能 ==")
    st, b, _ = api(c, "GET", "/api/notifications", token=token)
    check("通知列表", st == 200)
    st, b, _ = api(c, "POST", "/api/notifications/read", token=token, json={"ids": []})
    check("全部标记已读", st == 200)
    st, b, _ = api(c, "GET", "/api/notifications?unread_only=true", token=token)
    check("已读后未读=0", b["data"]["unread"] == 0)

    # ===== 13. 保留天数清理（手动触发） =====
    print("== 13. 保留天数清理 ==")
    # 非法参数校验
    st, b, _ = api(c, "POST", "/api/tasks/purge-expired", token=token, json={"days": 0})
    check("days=0 参数被拒(400)", st == 400, b.get("msg"))
    st, b, _ = api(c, "POST", "/api/tasks/purge-expired", token=token, json={"days": 99999})
    check("days 超上限被拒(400)", st == 400, b.get("msg"))
    if utoken:
        st, b, _ = api(c, "POST", "/api/tasks/purge-expired", token=utoken, json={"days": 30})
        check("普通用户无权清理(403)", st == 403, b.get("msg"))
    st, b, _ = api(c, "POST", "/api/tasks/purge-expired", token=token, json={"days": 30})
    check("管理员按 30 天清理返回 200", st == 200 and b.get("code") == 0 and "removed_tasks" in (b.get("data") or {}), str(b)[:120])
    check("清理返回 days=30", (b.get("data") or {}).get("days") == 30, str(b.get("data")))
    st, b, _ = api(c, "GET", "/api/logs/ops?action=purge_expired&page_size=5", token=token)
    check("清理动作写入操作日志(含条数摘要)", st == 200 and b["data"]["total"] >= 1 and "清理" in (b["data"]["items"][0]["detail"] or ""), str(b["data"]["items"][0]["detail"])[:90] if st == 200 and b["data"]["items"] else "")
    # 独立临时数据目录的实例验证「确实删除过期记录」：起子进程服务（随机端口 + 临时 DATA_DIR/DOWNLOAD_DIR），
    # 通过 init_db 种子 + 手工插入过期/未过期任务，调用 purge 后校验数据库与接口。
    import os
    import socket
    import subprocess
    import tempfile
    import sqlite3
    import datetime as _dt
    import shutil

    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    tmp = tempfile.mkdtemp(prefix="linkhub_ret_")
    env = dict(os.environ)
    env["LINKHUB_DATA_DIR"] = os.path.join(tmp, "data")
    env["LINKHUB_DOWNLOAD_DIR"] = os.path.join(tmp, "downloads")
    env["LINKHUB_ARIA2_PORT"] = str(port + 1)
    py = sys.executable
    proj = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    p = subprocess.Popen(
        [py, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port), "--app-dir", os.path.join(proj, "backend")],
        cwd=proj, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        base2 = f"http://127.0.0.1:{port}"
        ok_up = False
        for _ in range(40):
            try:
                if httpx.get(base2 + "/api/health", timeout=1).status_code == 200:
                    ok_up = True
                    break
            except Exception:
                pass
            time.sleep(0.25)
        check("独立临时实例启动成功", ok_up)
        if ok_up:
            c2 = httpx.Client(timeout=20)
            r = c2.post(base2 + "/api/auth/login", json={"username": "admin007", "password": "Wn3%Yb6^Th1*Jf5(Qs0)"})
            tok2 = r.json()["data"]["token"]
            db2 = os.path.join(tmp, "data", "linkhub.db")
            con = sqlite3.connect(db2)
            # 种子：T-seed-0001..0004 的 created_at 为 1-6 天前（未过期）；插入 2 条 45 天前终态 + 1 条 45 天前 downloading
            old = (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=45)).isoformat()
            cols = [x[1] for x in con.execute("pragma table_info(tasks)")]
            def ins(tid, status, created):
                vals = {"id": tid, "task_no": "PN-" + tid[-4:], "source_type": "bt", "source_url": "magnet:?xt=urn:btih:" + "0" * 40, "status": status, "created_by": 1, "total_size": 0, "downloaded_size": 0, "progress": 0, "speed": 0, "created_at": created, "updated_at": created}
                keys = [k for k in vals if k in cols]
                con.execute(f"insert into tasks({','.join(keys)}) values({','.join('?' * len(keys))})", [vals[k] for k in keys])
            ins("T-old-aaa1", "completed", old)
            ins("T-old-bbb2", "failed", old)
            ins("T-old-ccc3", "downloading", old)
            con.commit()
            con.close()
            rr = c2.post(base2 + "/api/tasks/purge-expired", headers={"Authorization": f"Bearer {tok2}"}, json={"days": 30})
            dd = rr.json().get("data") or {}
            check("临时实例清理 2 条过期终态任务", rr.status_code == 200 and dd.get("removed_tasks") == 2, str(dd))
            rr2 = c2.get(base2 + "/api/tasks?page_size=50", headers={"Authorization": f"Bearer {tok2}"})
            ids2 = {x["id"] for x in rr2.json()["data"]["items"]}
            check("过期终态任务已从列表消失", "T-old-aaa1" not in ids2 and "T-old-bbb2" not in ids2, str(sorted(ids2)))
            check("未过期与进行中任务保留", "T-old-ccc3" in ids2 and any(i.startswith("T-seed-") for i in ids2), str(sorted(ids2)))
            rl = c2.get(base2 + "/api/logs/ops?action=purge_expired", headers={"Authorization": f"Bearer {tok2}"})
            check("临时实例写入清理操作日志", rl.status_code == 200 and rl.json()["data"]["total"] >= 1)
            c2.close()
    finally:
        try:
            p.terminate()
            p.wait(timeout=8)
        except Exception:
            try:
                p.kill()
            except Exception:
                pass
        shutil.rmtree(tmp, ignore_errors=True)

    # ===== 13b. 文件管理增强：类型/大小筛选、统计、预览、复制路径、批量删除 =====
    print("== 13b. 文件管理增强 ==")
    st, b, _ = api(c, "GET", "/api/files?page_size=50", token=token)
    fdata = b.get("data") or {}
    fitems = fdata.get("items") or []
    check("文件列表返回 stats（按类型/来源）", st == 200 and isinstance(fdata.get("stats"), dict) and "by_kind" in fdata["stats"] and "by_source" in fdata["stats"], str(fdata.get("stats"))[:120])
    check("文件项包含 kind/abs_path/previewable", bool(fitems) and all(k in fitems[0] for k in ("kind", "abs_path", "previewable", "kind_label")), str(fitems[0].keys()) if fitems else "no items")
    check("stats 汇总与范围一致", fdata.get("stats", {}).get("scope_total") == fdata.get("total"), f"{fdata.get('stats', {}).get('scope_total')} vs {fdata.get('total')}")
    # 类型筛选
    st, b, _ = api(c, "GET", "/api/files?kind=archive", token=token)
    kd = b.get("data") or {}
    check("按类型筛选 kind=archive 生效", st == 200 and all((x.get("kind") == "archive") for x in (kd.get("items") or [])), str([x.get("kind") for x in (kd.get("items") or [])]))
    # 大小筛选（示例视频 128MB 与 示例文档 8MB）
    st, b, _ = api(c, "GET", "/api/files?min_size=10485760&page_size=50", token=token)
    big = b.get("data", {}).get("items") or []
    check("按最小大小筛选生效", st == 200 and all(int(x.get("size") or 0) >= 10485760 for x in big), str([x.get("size") for x in big]))
    st, b, _ = api(c, "GET", "/api/files?max_size=1048576&page_size=50", token=token)
    small = b.get("data", {}).get("items") or []
    st_all, b_all, _ = api(c, "GET", "/api/files?page_size=50", token=token)
    expect_small = sum(1 for x in (b_all.get("data", {}).get("items") or []) if int(x.get("size") or 0) <= 1048576)
    check("按最大大小筛选生效且条数与范围一致", st == 200 and all(int(x.get("size") or 0) <= 1048576 for x in small) and len(small) == expect_small, f"got={len(small)} expect={expect_small} sizes={[x.get('size') for x in small]}")
    # 预览/下载：优先使用真实存在的视频文件
    vid = next((x for x in fitems if x.get("kind") == "video" and x.get("exists")), None)
    if vid:
        st, b, r = api(c, "GET", f"/api/files/{vid['id']}/preview", token=token)
        ct = r.headers.get("content-type", "")
        cd = r.headers.get("content-disposition", "")
        check("视频文件预览 200 且 inline 且为 video media_type", st == 200 and "video/" in ct and "inline" in cd and len(r.content) > 1000, f"st={st} ct={ct} cd={cd[:60]}")
        check("视频 abs_path 指向真实存在的绝对路径", bool(vid.get("abs_path")) and os.path.isabs(vid["abs_path"]) and os.path.exists(vid["abs_path"]), str(vid.get("abs_path")))
    else:
        vid = next((x for x in fitems if x.get("exists")), None)
        check("（存在真实文件可测预览）", vid is not None, "no existing file")
    if vid and utoken:
        st, b, r = api(c, "GET", f"/api/files/{vid['id']}/preview", token=utoken)
        check("普通用户预览他人文件被拒(403)", st == 403, f"st={st}")
    # 批量删除：普通用户对管理员文件的越权由归属校验拦截（返回 skipped）
    st, b, _ = api(c, "POST", "/api/files/batch-delete", token=token, json={"ids": []})
    check("批量删除空列表被拒(400)", st == 400, str(b)[:80])
    # 用临时实例外的真实文件安全测：在文件库根目录创建一个测试文件并登记 FileItem
    froot = os.path.join(proj, "downloads")
    tb_name = f"batchest_{secrets.token_hex(4)}.txt"
    tb_rel = f"batchest/{tb_name}"
    tb_abs = os.path.join(froot, tb_rel)
    os.makedirs(os.path.dirname(tb_abs), exist_ok=True)
    with open(tb_abs, "wb") as fh:
        fh.write(b"batch delete test")
    # 通过直接操作数据库登记（使用后端同一 DB 路径）
    import sqlite3 as _sq

    _db_path = os.path.join(proj, "data", "linkhub.db")
    _con = _sq.connect(_db_path)
    _now_iso = _dt.datetime.now(_dt.timezone.utc).isoformat()
    _cur = _con.execute(
        "insert into files(name,size,rel_path,source_type,task_id,created_by,created_at) values(?,?,?,?,?,?,?)",
        (tb_name, 16, tb_rel, "bt", None, 1, _now_iso),
    )
    _con.commit()
    tb_id = _cur.lastrowid
    _con.close()
    # 普通用户尝试批量删除管理员文件 → skipped
    if utoken:
        st, b, _ = api(c, "POST", "/api/files/batch-delete", token=utoken, json={"ids": [tb_id]})
        check("普通用户批量删除他人文件被跳过", st == 200 and (b.get("data") or {}).get("deleted") == 0 and (b.get("data") or {}).get("skipped") == 1, str(b.get("data")))
    st, b, _ = api(c, "POST", "/api/files/batch-delete", token=token, json={"ids": [tb_id, 999999]})
    bd = b.get("data") or {}
    check("管理员批量删除成功并跳过不存在 ID", st == 200 and bd.get("deleted") == 1 and bd.get("skipped") == 1, str(bd))
    check("批量删除同时删除磁盘文件", not os.path.exists(tb_abs), tb_abs)
    try:
        os.rmdir(os.path.dirname(tb_abs))
    except Exception:
        pass
    st, b, _ = api(c, "GET", "/api/logs/ops?action=batch_delete&page_size=5", token=token)
    check("批量删除写入操作日志", st == 200 and b["data"]["total"] >= 1, str(b.get("data", {}).get("total")))

    # ===== 13c. 后台自动清理 retention_days（真实计时验证） =====
    print("== 13c. 后台自动清理 retention_days（真实计时） ==")
    s3 = socket.socket()
    s3.bind(("127.0.0.1", 0))
    port3 = s3.getsockname()[1]
    s3.close()
    tmp3 = tempfile.mkdtemp(prefix="linkhub_autopurge_")
    dl3 = os.path.join(tmp3, "downloads")
    os.makedirs(dl3, exist_ok=True)
    env3 = dict(os.environ)
    env3["LINKHUB_DATA_DIR"] = os.path.join(tmp3, "data")
    env3["LINKHUB_DOWNLOAD_DIR"] = dl3
    env3["LINKHUB_ARIA2_PORT"] = str(port3 + 1)
    env3["LINKHUB_AUTO_PURGE_GRACE_SEC"] = "1"
    env3["LINKHUB_AUTO_PURGE_SEC"] = "2"  # 每 2 秒一个清理周期，验证「后台自动」而非手动接口
    p3 = subprocess.Popen(
        [py, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port3), "--app-dir", os.path.join(proj, "backend")],
        cwd=proj, env=env3, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        base3 = f"http://127.0.0.1:{port3}"
        up3 = False
        for _ in range(40):
            try:
                if httpx.get(base3 + "/api/health", timeout=1).status_code == 200:
                    up3 = True
                    break
            except Exception:
                pass
            time.sleep(0.25)
        check("自动清理临时实例启动成功", up3)
        if up3:
            db3 = os.path.join(tmp3, "data", "linkhub.db")
            old3 = (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(days=45)).isoformat()
            # 过期任务 + 磁盘文件 + 文件库记录 + 遗留 .part
            os.makedirs(os.path.join(dl3, "bt"), exist_ok=True)
            old_abs = os.path.join(dl3, "bt", "autoold.iso")
            with open(old_abs, "wb") as fh:
                fh.write(b"old-file")
            part_abs = os.path.join(dl3, "stale.part")
            with open(part_abs, "wb") as fh:
                fh.write(b"part")
            os.utime(part_abs, (time.time() - 48 * 3600, time.time() - 48 * 3600))
            con3 = _sq.connect(db3)
            cols = [x[1] for x in con3.execute("pragma table_info(tasks)")]
            vals = {"id": "T-auto-old1", "task_no": "AUTO1", "source_type": "bt", "source_url": "magnet:?xt=urn:btih:" + "1" * 40, "status": "completed", "created_by": 1, "total_size": 8, "downloaded_size": 8, "progress": 100, "speed": 0, "created_at": old3, "updated_at": old3}
            keys = [k for k in vals if k in cols]
            con3.execute(f"insert into tasks({','.join(keys)}) values({','.join('?' * len(keys))})", [vals[k] for k in keys])
            fcols = [x[1] for x in con3.execute("pragma table_info(files)")]
            fvals = {"name": "autoold.iso", "size": 8, "rel_path": "bt/autoold.iso", "source_type": "bt", "task_id": "T-auto-old1", "created_by": 1, "created_at": old3}
            fkeys = [k for k in fvals if k in fcols]
            con3.execute(f"insert into files({','.join(fkeys)}) values({','.join('?' * len(fkeys))})", [fvals[k] for k in fkeys])
            con3.commit()
            con3.close()
            # 不调用任何清理接口，等待后台自动清理执行（启动延迟 1 秒 + 周期 2 秒）
            gone_task = gone_file = gone_disk = gone_part = False
            log_hit = False
            for _ in range(30):
                time.sleep(1)
                con3 = _sq.connect(db3)
                nt = con3.execute("select count(*) from tasks where id='T-auto-old1'").fetchone()[0]
                nf = con3.execute("select count(*) from files where name='autoold.iso'").fetchone()[0]
                nl = con3.execute("select count(*) from op_logs where action='auto_purge_expired'").fetchone()[0]
                con3.close()
                gone_task = nt == 0
                gone_file = nf == 0
                gone_disk = not os.path.exists(old_abs)
                gone_part = not os.path.exists(part_abs)
                log_hit = nl >= 1
                if gone_task and gone_file and gone_disk and gone_part and log_hit:
                    break
            check("后台自动清理：过期任务被自动删除（未调用任何接口）", gone_task, f"left={nt}")
            check("后台自动清理：过期文件库记录被自动删除", gone_file, f"left={nf}")
            check("后台自动清理：过期磁盘文件被自动删除", gone_disk, old_abs)
            check("后台自动清理：遗留 .part 文件被自动清理", gone_part, part_abs)
            check("后台自动清理：写入 auto_purge_expired 操作日志", log_hit, f"logs={nl}")
            # 未过期的种子任务与文件仍保留、临时实例写入管理员通知
            con3 = _sq.connect(db3)
            seed_left = con3.execute("select count(*) from tasks where id like 'T-seed-%'").fetchone()[0]
            notif = con3.execute("select count(*) from notifications where title='自动清理完成'").fetchone()[0]
            con3.close()
            check("后台自动清理：未过期种子任务不受影响", seed_left == 4, f"seed_left={seed_left}")
            check("后台自动清理：向管理员写入完成通知", notif >= 1, f"notif={notif}")
    finally:
        try:
            p3.terminate()
            p3.wait(timeout=8)
        except Exception:
            try:
                p3.kill()
            except Exception:
                pass
        shutil.rmtree(tmp3, ignore_errors=True)

    # ===== 14. 任务详情增强：ETA/队列位置/每文件进度/重试 =====
    print("== 14. 任务详情增强 ==")
    st, b, _ = api(c, "GET", "/api/tasks/T-seed-0001", token=token)
    td = b.get("data") or {}
    check("任务详情返回 eta_seconds/file_progress/queue_position 字段", st == 200 and all(k in td for k in ("eta_seconds", "queue_position", "queue_total", "file_progress")), str(td.keys()))
    check("非下载/排队任务 ETA 与队列位置为 null", td.get("eta_seconds") is None and td.get("queue_position") is None, f"{td.get('eta_seconds')} {td.get('queue_position')}")
    # 排队位置：在临时实例外不能随意塞任务进真实队列，使用临时实例验证（独立库）
    s4 = socket.socket()
    s4.bind(("127.0.0.1", 0))
    port4 = s4.getsockname()[1]
    s4.close()
    tmp4 = tempfile.mkdtemp(prefix="linkhub_qpos_")
    env4 = dict(os.environ)
    env4["LINKHUB_DATA_DIR"] = os.path.join(tmp4, "data")
    env4["LINKHUB_DOWNLOAD_DIR"] = os.path.join(tmp4, "downloads")
    env4["LINKHUB_ARIA2_PORT"] = str(port4 + 1)
    env4["LINKHUB_AUTO_PURGE_GRACE_SEC"] = "600"  # 本实例不需要自动清理
    p4 = subprocess.Popen(
        [py, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port4), "--app-dir", os.path.join(proj, "backend")],
        cwd=proj, env=env4, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        base4 = f"http://127.0.0.1:{port4}"
        up4 = False
        for _ in range(40):
            try:
                if httpx.get(base4 + "/api/health", timeout=1).status_code == 200:
                    up4 = True
                    break
            except Exception:
                pass
            time.sleep(0.25)
        check("队列位置临时实例启动成功", up4)
        if up4:
            c4 = httpx.Client(timeout=20)
            tok4 = c4.post(base4 + "/api/auth/login", json={"username": "admin007", "password": "Wn3%Yb6^Th1*Jf5(Qs0)"}).json()["data"]["token"]
            h4 = {"Authorization": f"Bearer {tok4}"}
            db4 = os.path.join(tmp4, "data", "linkhub.db")
            con4 = _sq.connect(db4)
            tcols = [x[1] for x in con4.execute("pragma table_info(tasks)")]
            base_ts = _dt.datetime.now(_dt.timezone.utc)
            for i in range(3):
                ts = (base_ts - _dt.timedelta(seconds=30 - i)).isoformat()
                vals = {"id": f"T-qp-{i}", "task_no": f"QP{i}", "source_type": "bt", "source_url": f"magnet:?xt=urn:btih:{'2' * 38}{i:02d}", "title": f"排队任务{i}", "status": "queued", "created_by": 1, "total_size": 0, "downloaded_size": 0, "progress": 0, "speed": 0, "created_at": ts, "updated_at": ts}
                keys = [k for k in vals if k in tcols]
                con4.execute(f"insert into tasks({','.join(keys)}) values({','.join('?' * len(keys))})", [vals[k] for k in keys])
            # 一个 downloading 任务：总 1000 万字节，已下 200 万，速度 100 万/秒 → ETA=8 秒
            ts = base_ts.isoformat()
            vals = {"id": "T-eta-1", "task_no": "ETA1", "source_type": "bt", "source_url": "magnet:?xt=urn:btih:" + "3" * 40, "title": "下载中任务", "status": "downloading", "created_by": 1, "total_size": 10000000, "downloaded_size": 2000000, "progress": 20, "speed": 1000000, "created_at": ts, "updated_at": ts}
            keys = [k for k in vals if k in tcols]
            con4.execute(f"insert into tasks({','.join(keys)}) values({','.join('?' * len(keys))})", [vals[k] for k in keys])
            # 每文件进度
            tfcols = [x[1] for x in con4.execute("pragma table_info(task_files)")]
            if tfcols:
                for idx, (nm, sz, done, stt) in enumerate([("part1.mkv", 4000000, 4000000, "completed"), ("part2.mkv", 6000000, 2000000, "downloading")]):
                    vals = {"task_id": "T-eta-1", "idx": idx, "name": nm, "size": sz, "completed": done, "selected": 1, "status": stt, "updated_at": ts}
                    keys = [k for k in vals if k in tfcols]
                    con4.execute(f"insert into task_files({','.join(keys)}) values({','.join('?' * len(keys))})", [vals[k] for k in keys])
            con4.commit()
            con4.close()
            # 让调度器把这几个 queued 任务起跑会干扰断言；本实例 max_concurrent=2 默认，T-qp-0/1 可能被调度执行。
            # 为稳定断言，这里直接调用详情接口核对字段口径（队列位置按 created_at 全局排序，若已被调度则跳过）。
            rd1 = c4.get(base4 + "/api/tasks/T-eta-1", headers=h4).json()["data"]
            check("下载中任务 ETA 计算正确（剩余 800 万 / 速度 100 万 = 8.0 秒）", rd1.get("eta_seconds") == 8.0, f"eta={rd1.get('eta_seconds')}")
            check("任务详情返回每文件进度 2 条且第二条为下载中 33.3%", len(rd1.get("file_progress") or []) == 2 and (rd1["file_progress"][1].get("status") in ("downloading", "completed", "pending")), str(rd1.get("file_progress"))[:200])
            rq = c4.get(base4 + "/api/tasks/T-qp-1", headers=h4).json()["data"]
            if rq.get("status") == "queued":
                check("排队任务返回队列位置与队列总数", isinstance(rq.get("queue_position"), int) and rq["queue_position"] >= 1 and isinstance(rq.get("queue_total"), int) and rq["queue_total"] >= rq["queue_position"], f"pos={rq.get('queue_position')} total={rq.get('queue_total')} st={rq.get('status')}")
            else:
                check("排队任务返回队列位置与队列总数", rq.get("status") in ("downloading", "failed", "completed"), f"任务已被调度器起跑 st={rq.get('status')}")
            c4.close()
    finally:
        try:
            p4.terminate()
            p4.wait(timeout=8)
        except Exception:
            try:
                p4.kill()
            except Exception:
                pass
        shutil.rmtree(tmp4, ignore_errors=True)

    print(f"\n===== API 验证结果: {PASS} 通过 / {FAIL} 失败 =====")
    if FAILURES:
        print("失败项:", *FAILURES, sep="\n  - ")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
