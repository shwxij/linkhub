"""验证：平台共享 Cookie 回退（让其他用户用分享链接也能用）+ 原生下载票据（点击即下载）。

独立临时实例（随机端口 + 临时 LINKHUB_DATA_DIR / LINKHUB_DOWNLOAD_DIR），不触碰真实数据。
运行： python tests/test_share_and_ticket.py
"""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import uuid

import httpx

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY = sys.executable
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


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def api(c, base, method, path, token=None, **kw):
    headers = kw.pop("headers", {})
    if token:
        headers["X-Auth-Token"] = token
    r = c.request(method, base + path, headers=headers, **kw)
    try:
        body = r.json()
    except Exception:
        body = {"_raw": r.text[:200]}
    return r.status_code, body, r


def main():
    root = tempfile.mkdtemp(prefix="lh_share_")
    data_dir = os.path.join(root, "data")
    dl_dir = os.path.join(root, "downloads")
    os.makedirs(data_dir)
    os.makedirs(dl_dir)
    port = free_port()
    env = dict(os.environ)
    env.update(
        {
            "LINKHUB_DATA_DIR": data_dir,
            "LINKHUB_DOWNLOAD_DIR": dl_dir,
            "LINKHUB_ADMIN_PASSWORD": "TestAdmin@12345",
            "PYTHONIOENCODING": "utf-8",
        }
    )
    proc = subprocess.Popen(
        [PY, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port), "--app-dir", "backend"],
        cwd=ROOT_DIR,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        c = httpx.Client(timeout=60)
        ok = False
        for _ in range(60):
            try:
                st, _, _ = api(c, base, "GET", "/api/health")
                if st == 200:
                    ok = True
                    break
            except Exception:
                pass
            time.sleep(0.5)
        check("临时实例启动健康检查 200", ok)
        if not ok:
            return

        # 管理员登录
        st, b, _ = api(c, base, "POST", "/api/auth/login", json={"username": "admin007", "password": "TestAdmin@12345"})
        check("管理员登录成功", st == 200 and b.get("code") == 0)
        atok = b["data"]["token"]

        # 管理员设置平台共享 Cookie（模拟已配置好的平台 Cookie）
        FAKE_BILI = "SESSDATA=shared_demo_sess; bili_jct=shared_jct; DedeUserID=123456"
        FAKE_QUARK = "__pus=shared_pus; __puus=shared_puus"
        st, b, _ = api(
            c, base, "PUT", "/api/settings", token=atok,
            json={"bili_cookie_shared": FAKE_BILI, "quark_cookie_shared": FAKE_QUARK, "share_platform_cookies": True},
        )
        check("超管保存平台共享 Cookie 并开启共享", st == 200 and b.get("code") == 0, str(b)[:200])

        st, b, _ = api(c, base, "GET", "/api/settings", token=atok)
        d = b.get("data", {})
        check("设置接口返回共享 Cookie 脱敏状态", d.get("has_bili_cookie_shared") is True and d.get("has_quark_cookie_shared") is True)
        check("设置接口不下发共享 Cookie 明文", FAKE_BILI not in json.dumps(d) and FAKE_QUARK not in json.dumps(d))
        check("超管有效 Cookie 来源=shared（本人未配个人 Cookie）", d.get("effective_bili_cookie_source") == "shared")

        # 新注册用户（模拟“别的用户”用分享链接访问）
        uname = "other_" + uuid.uuid4().hex[:6]
        st, b, _ = api(c, base, "POST", "/api/auth/register", json={"username": uname, "password": "Other@12345"})
        check("其他用户注册成功", st == 200 and b.get("code") == 0)
        otok = b["data"]["token"]

        st, b, _ = api(c, base, "GET", "/api/settings", token=otok)
        d2 = b.get("data", {})
        check("其他用户有效 Cookie 来源=shared（回退平台共享生效）", d2.get("effective_bili_cookie_source") == "shared" and d2.get("effective_quark_cookie_source") == "shared", str(d2)[:300])
        check("其他用户仍看不到共享 Cookie 明文", FAKE_BILI not in json.dumps(d2))

        # 关闭共享后，其他用户不再获得回退
        st, b, _ = api(c, base, "PUT", "/api/settings", token=atok, json={"share_platform_cookies": False})
        check("超管关闭共享开关", st == 200 and b.get("code") == 0)
        st, b, _ = api(c, base, "GET", "/api/settings", token=otok)
        d3 = b.get("data", {})
        check("关闭共享后其他用户有效来源=none", d3.get("effective_bili_cookie_source") == "none" and d3.get("effective_quark_cookie_source") == "none")
        # 再打开，后续票据测试继续
        api(c, base, "PUT", "/api/settings", token=atok, json={"share_platform_cookies": True})

        # 其他用户不能修改共享 Cookie（越权防护）
        st, b, _ = api(c, base, "PUT", "/api/settings", token=otok, json={"bili_cookie_shared": "x"})
        check("普通用户不能修改平台共享 Cookie（403）", st == 403, f"st={st}")

        # 用户个人 Cookie 优先于共享 Cookie
        st, b, _ = api(c, base, "PUT", "/api/settings", token=otok, json={"bili_cookie": "SESSDATA=own_sess; bili_jct=own_jct"})
        check("普通用户保存个人 Cookie 成功", st == 200 and b.get("code") == 0)
        st, b, _ = api(c, base, "GET", "/api/settings", token=otok)
        d4 = b.get("data", {})
        check("个人 Cookie 优先（来源=user）", d4.get("effective_bili_cookie_source") == "user", str(d4.get("effective_bili_cookie_source")))

        # ---------- 原生下载票据 ----------
        # 直接写一条文件库记录 + 真实文件（避免依赖外网下载）
        from sqlalchemy import create_engine
        import sqlite3
        db_path = os.path.join(data_dir, "linkhub.db")
        rel = "bilibili/demo-native-download.txt"
        fpath = os.path.join(dl_dir, rel)
        os.makedirs(os.path.dirname(fpath), exist_ok=True)
        payload = b"hello-linkhub-native-download\n" * 100
        with open(fpath, "wb") as fh:
            fh.write(payload)
        con = sqlite3.connect(db_path)
        cur = con.execute(
            "insert into files (task_id, name, size, rel_path, source_type, created_by, created_at) values (?,?,?,?,?,?, datetime('now'))",
            (None, "demo-native-download.txt", len(payload), rel, "bilibili", 1),
        )
        fid = cur.lastrowid
        con.commit()
        con.close()

        # 未登录不能领票
        st, b, _ = api(c, base, "POST", f"/api/files/{fid}/ticket")
        check("未登录领票被拒绝（401）", st == 401)

        # 其他用户不是文件所有者 → 不能领票
        st, b, _ = api(c, base, "POST", f"/api/files/{fid}/ticket", token=otok)
        check("无权限用户领票被拒绝（403）", st == 403, f"st={st}")

        # 管理员（所有者）领票
        st, b, _ = api(c, base, "POST", f"/api/files/{fid}/ticket", token=atok)
        check("文件所有者领票成功", st == 200 and b.get("code") == 0 and b["data"].get("ticket"))
        url = b["data"].get("url", "")
        check("票据返回原生下载 URL", url.startswith("/api/files/download-by-ticket/"), url)

        # 用票据下载（不带任何鉴权头）→ 200 且内容一致
        r = c.get(base + url)
        check("凭票据原生下载 200", r.status_code == 200, str(r.status_code))
        check("票据下载内容与文件名正确", r.content == payload and "attachment" in r.headers.get("content-disposition", "").lower())
        check("票据下载不使用 Cookie 鉴权（无用户登录态也可）", "set-cookie" not in r.headers)

        # 伪造票据被拒绝
        r = c.get(base + "/api/files/download-by-ticket/invalid-ticket-xxx")
        check("伪造票据被拒绝（401）", r.status_code == 401, str(r.status_code))

        # 票据绑定文件：另一条记录的文件不能借用该票据
        rel2 = "bilibili/demo-native-download-2.txt"
        fpath2 = os.path.join(dl_dir, rel2)
        with open(fpath2, "wb") as fh:
            fh.write(b"other file")
        con = sqlite3.connect(db_path)
        cur = con.execute(
            "insert into files (task_id, name, size, rel_path, source_type, created_by, created_at) values (?,?,?,?,?,?, datetime('now'))",
            (None, "demo-native-download-2.txt", 10, rel2, "bilibili", 1),
        )
        fid2 = cur.lastrowid
        con.commit()
        con.close()
        st, b, _ = api(c, base, "POST", f"/api/files/{fid}/ticket", token=atok)
        t2 = b["data"]["ticket"]
        check("票据绑定文件：URL 不含其他文件 ID", f"/{fid2}/" not in b["data"]["url"])
        # 直接用 ticket 下载仍是票据绑定的那个文件，不会越权拿到 fid2 的内容
        r = c.get(base + b["data"]["url"])
        check("票据只下载其绑定文件", r.status_code == 200 and r.content == payload)

    finally:
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
        shutil.rmtree(root, ignore_errors=True)

    print(f"\n===== 结果: {PASS} 通过 / {FAIL} 失败 =====")
    if FAILURES:
        print("失败项:", *FAILURES, sep="\n  - ")
        sys.exit(1)


if __name__ == "__main__":
    main()
