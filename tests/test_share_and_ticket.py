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

        # ---------- 四平台共享（bili/quark/douyin/wechat）+ 逐平台共享开关 ----------
        FAKE_DOUYIN = "ttwid=shared_ttwid_demo; __ac_nonce=shared_nonce_demo"
        FAKE_WECHAT = "sessionid=shared_wechat_demo; wxuin=1234567890"

        # 先关闭总开关，模拟「管理员此前关闭了共享」
        st, b, _ = api(c, base, "PUT", "/api/settings", token=atok, json={"share_platform_cookies": False})
        check("预处理：关闭共享总开关", st == 200 and b.get("code") == 0)

        # 保存四平台共享 Cookie，同时只显式打开抖音共享（不传总开关）→ 应自动开启总开关
        st, b, _ = api(
            c, base, "PUT", "/api/settings", token=atok,
            json={
                "bili_cookie_shared": FAKE_BILI,
                "quark_cookie_shared": FAKE_QUARK,
                "douyin_cookie_shared": FAKE_DOUYIN,
                "wechat_cookie_shared": FAKE_WECHAT,
                "share_cookie_kinds": {"douyin": True},
            },
        )
        check("超管保存四平台共享 Cookie + 单平台共享（不传总开关）", st == 200 and b.get("code") == 0, str(b)[:200])
        st, b, _ = api(c, base, "GET", "/api/settings", token=atok)
        d5 = b.get("data", {})
        check("未传总开关时：单平台共享自动开启总开关", d5.get("share_platform_cookies") is True, str(d5.get("share_platform_cookies")))
        check("设置接口返回四平台共享状态（has_*_cookie_shared）",
              all(d5.get(f"has_{k}_cookie_shared") is True for k in ("bili", "quark", "douyin", "wechat")))
        check("设置接口返回逐平台共享开关 share_cookie_kinds（四个均为 True）",
              isinstance(d5.get("share_cookie_kinds"), dict)
              and all(d5["share_cookie_kinds"].get(k) is True for k in ("bili", "quark", "douyin", "wechat")),
              str(d5.get("share_cookie_kinds")))
        check("设置接口不下发四平台共享 Cookie 明文",
              all(x not in json.dumps(d5) for x in (FAKE_BILI, FAKE_QUARK, FAKE_DOUYIN, FAKE_WECHAT)))
        check("视频号共享 Cookie 脱敏字段存在且非空", bool(d5.get("wechat_cookie_shared_masked")), str(d5.get("wechat_cookie_shared_masked")))

        # 普通用户未配置个人 Cookie → 默认回退到管理员共享的 Cookie（夸克/抖音/视频号；B站为个人优先）
        st, b, _ = api(c, base, "GET", "/api/settings", token=otok)
        d6 = b.get("data", {})
        check("普通用户未配置时默认使用管理员共享 Cookie（quark/douyin/wechat=shared）",
              d6.get("effective_quark_cookie_source") == "shared"
              and d6.get("effective_douyin_cookie_source") == "shared"
              and d6.get("effective_wechat_cookie_source") == "shared",
              str({k: d6.get(k) for k in ("effective_quark_cookie_source", "effective_douyin_cookie_source", "effective_wechat_cookie_source")}))
        check("普通用户个人 B 站 Cookie 仍优先（user）", d6.get("effective_bili_cookie_source") == "user")

        # 逐平台关闭抖音共享：仅抖音失效，其余平台不受影响；超管本人仍可用共享
        st, b, _ = api(c, base, "PUT", "/api/settings", token=atok, json={"share_cookie_kinds": {"douyin": False}})
        check("超管单独关闭抖音共享", st == 200 and b.get("code") == 0)
        st, b, _ = api(c, base, "GET", "/api/settings", token=otok)
        d7 = b.get("data", {})
        check("逐平台开关：关闭抖音后普通用户抖音来源=none", d7.get("effective_douyin_cookie_source") == "none", str(d7.get("effective_douyin_cookie_source")))
        check("逐平台开关：关闭抖音不影响夸克/视频号共享",
              d7.get("effective_quark_cookie_source") == "shared" and d7.get("effective_wechat_cookie_source") == "shared")
        check("逐平台开关：share_cookie_kinds.douyin=False 其余 True",
              d7.get("share_cookie_kinds", {}).get("douyin") is False
              and d7.get("share_cookie_kinds", {}).get("wechat") is True
              and d7.get("share_cookie_kinds", {}).get("quark") is True,
              str(d7.get("share_cookie_kinds")))
        st, b, _ = api(c, base, "GET", "/api/settings", token=atok)
        d7a = b.get("data", {})
        check("超管本人不受平台共享开关影响（仍可用抖音共享）", d7a.get("effective_douyin_cookie_source") == "shared", str(d7a.get("effective_douyin_cookie_source")))

        # 再单独打开抖音共享 → 恢复
        st, b, _ = api(c, base, "PUT", "/api/settings", token=atok, json={"share_cookie_kinds": {"douyin": True}})
        check("超管单独重新开启抖音共享", st == 200 and b.get("code") == 0)
        st, b, _ = api(c, base, "GET", "/api/settings", token=otok)
        d8 = b.get("data", {})
        check("重新开启后普通用户抖音来源恢复 shared", d8.get("effective_douyin_cookie_source") == "shared", str(d8.get("effective_douyin_cookie_source")))

        # 总开关关闭 → 四个平台对普通用户全部失效（个人 Cookie 仍生效）；各平台开关恢复跟随总开关
        st, b, _ = api(c, base, "PUT", "/api/settings", token=atok, json={"share_platform_cookies": False})
        check("超管关闭共享总开关（四平台）", st == 200 and b.get("code") == 0)
        st, b, _ = api(c, base, "GET", "/api/settings", token=otok)
        d9 = b.get("data", {})
        check("关闭总开关后普通用户四平台来源=none（B站仍为个人 user）",
              d9.get("effective_quark_cookie_source") == "none"
              and d9.get("effective_douyin_cookie_source") == "none"
              and d9.get("effective_wechat_cookie_source") == "none"
              and d9.get("effective_bili_cookie_source") == "user",
              str({k: d9.get(k) for k in ("effective_bili_cookie_source", "effective_quark_cookie_source", "effective_douyin_cookie_source", "effective_wechat_cookie_source")}))
        check("总开关关闭时 share_cookie_kinds 全部为 False",
              all(d9.get("share_cookie_kinds", {}).get(k) is False for k in ("bili", "quark", "douyin", "wechat")),
              str(d9.get("share_cookie_kinds")))
        # 重新打开总开关 → 四平台跟随总开关恢复共享
        st, b, _ = api(c, base, "PUT", "/api/settings", token=atok, json={"share_platform_cookies": True})
        check("超管重新开启共享总开关", st == 200 and b.get("code") == 0)
        st, b, _ = api(c, base, "GET", "/api/settings", token=otok)
        d10 = b.get("data", {})
        check("重新开启总开关后四平台恢复跟随共享（quark/douyin/wechat=shared）",
              d10.get("effective_quark_cookie_source") == "shared"
              and d10.get("effective_douyin_cookie_source") == "shared"
              and d10.get("effective_wechat_cookie_source") == "shared",
              str({k: d10.get(k) for k in ("effective_quark_cookie_source", "effective_douyin_cookie_source", "effective_wechat_cookie_source")}))

        # 清除单个平台共享 Cookie（视频号）→ 仅视频号失效
        st, b, _ = api(c, base, "PUT", "/api/settings", token=atok, json={"clear_cookie_shared": ["wechat"]})
        check("超管清除视频号共享 Cookie", st == 200 and b.get("code") == 0)
        st, b, _ = api(c, base, "GET", "/api/settings", token=atok)
        d11 = b.get("data", {})
        check("清除后 has_wechat_cookie_shared=False 且脱敏为空",
              d11.get("has_wechat_cookie_shared") is False and d11.get("wechat_cookie_shared_masked") == "")
        check("清除视频号共享不影响抖音共享", d11.get("has_douyin_cookie_shared") is True)
        st, b, _ = api(c, base, "GET", "/api/settings", token=otok)
        d11b = b.get("data", {})
        check("清除后普通用户视频号来源=none，抖音仍 shared",
              d11b.get("effective_wechat_cookie_source") == "none" and d11b.get("effective_douyin_cookie_source") == "shared",
              str({k: d11b.get(k) for k in ("effective_wechat_cookie_source", "effective_douyin_cookie_source")}))

        # 普通用户越权：写入任意共享 Cookie / 平台开关 / 清除共享 → 403
        for payload, label in (
            ({"wechat_cookie_shared": "x"}, "普通用户写视频号共享 Cookie"),
            ({"douyin_cookie_shared": "x"}, "普通用户写抖音共享 Cookie"),
            ({"share_cookie_kinds": {"wechat": True}}, "普通用户改平台共享开关"),
            ({"clear_cookie_shared": ["wechat"]}, "普通用户清除共享 Cookie"),
            ({"share_platform_cookies": True}, "普通用户改共享总开关"),
        ):
            st, b, _ = api(c, base, "PUT", "/api/settings", token=otok, json=payload)
            check(f"{label} → 403", st == 403, f"st={st}")
        st, b, _ = api(c, base, "GET", "/api/settings", token=otok)
        d12 = b.get("data", {})
        check("普通用户越权写入未生效（抖音共享仍为真、视频号共享仍清空）",
              d12.get("has_douyin_cookie_shared") is True and d12.get("has_wechat_cookie_shared") is False)
        check("普通用户设置响应不含四平台共享 Cookie 明文",
              all(x not in json.dumps(d12) for x in (FAKE_BILI, FAKE_QUARK, FAKE_DOUYIN, FAKE_WECHAT)))

        # 未知平台名被忽略（不报错、不产生脏配置）
        st, b, _ = api(c, base, "PUT", "/api/settings", token=atok, json={"share_cookie_kinds": {"nope": True}})
        check("未知平台名被忽略（返回 200）", st == 200 and b.get("code") == 0, str(b)[:120])

        # 全量重新保存一次（保证票据测试段共享状态干净）
        api(c, base, "PUT", "/api/settings", token=atok, json={"bili_cookie_shared": FAKE_BILI, "quark_cookie_shared": FAKE_QUARK, "share_platform_cookies": True})

        # ---------- 管理员个人 Cookie 一键复制为平台共享（镜像） ----------
        # 先清空共享并关闭总开关，管理员保存个人 B站/视频号 Cookie（抖音/夸克不配）
        api(c, base, "PUT", "/api/settings", token=atok, json={"clear_cookie_shared": ["bili", "quark", "douyin", "wechat"], "share_platform_cookies": False})
        ADMIN_BILI = "SESSDATA=admin_personal_sess; bili_jct=admin_jct; DedeUserID=777"
        ADMIN_WECHAT = "hy_user=admin_personal_wx; hy_token=ADMIN_WX_TOKEN_777"
        st, b, _ = api(c, base, "PUT", "/api/settings", token=atok, json={"bili_cookie": ADMIN_BILI, "wechat_cookie": ADMIN_WECHAT})
        check("管理员保存个人 B站/视频号 Cookie", st == 200 and b.get("code") == 0)
        st, b, _ = api(c, base, "PUT", "/api/settings", token=atok, json={"mirror_admin_cookie_to_shared": True})
        check("超管一键复制个人 Cookie 为平台共享（True=四平台）", st == 200 and b.get("code") == 0, str(b)[:160])
        st, b, _ = api(c, base, "GET", "/api/settings", token=atok)
        dm = b.get("data", {})
        check("镜像后：已配置个人 Cookie 的平台共享已写入（bili/wechat）",
              dm.get("has_bili_cookie_shared") is True and dm.get("has_wechat_cookie_shared") is True)
        check("镜像后：未配置个人 Cookie 的平台共享仍为空（quark/douyin）",
              dm.get("has_quark_cookie_shared") is False and dm.get("has_douyin_cookie_shared") is False)
        check("镜像后：自动开启总开关且已复制平台共享中",
              dm.get("share_platform_cookies") is True
              and dm.get("share_cookie_kinds", {}).get("bili") is True
              and dm.get("share_cookie_kinds", {}).get("wechat") is True
              and dm.get("share_cookie_kinds", {}).get("quark") is False
              and dm.get("share_cookie_kinds", {}).get("douyin") is False,
              str(dm.get("share_cookie_kinds")))
        check("镜像后：共享 Cookie 脱敏且不含管理员个人明文",
              ADMIN_BILI not in json.dumps(dm) and ADMIN_WECHAT not in json.dumps(dm) and "ADMIN_WX_TOKEN_777" not in json.dumps(dm))
        st, b, _ = api(c, base, "GET", "/api/settings", token=otok)
        dm2 = b.get("data", {})
        check("镜像后：普通用户未配置的平台默认使用共享（bili 为个人 user，wechat=shared）",
              dm2.get("effective_bili_cookie_source") == "user" and dm2.get("effective_wechat_cookie_source") == "shared",
              str({k: dm2.get(k) for k in ("effective_bili_cookie_source", "effective_wechat_cookie_source")}))
        check("镜像后：未复制平台普通用户仍为 none（quark/douyin）",
              dm2.get("effective_quark_cookie_source") == "none" and dm2.get("effective_douyin_cookie_source") == "none")
        # 镜像后共享密文与管理员个人明文一致（服务端内部解密校验通过：共享来源可用）
        # 只镜像指定平台列表，并显式对该平台关闭共享（应复制但不共享）
        st, b, _ = api(c, base, "PUT", "/api/settings", token=atok, json={"clear_cookie_shared": ["wechat"], "share_platform_cookies": False})
        st, b, _ = api(c, base, "PUT", "/api/settings", token=atok, json={"mirror_admin_cookie_to_shared": ["wechat"], "share_cookie_kinds": {"wechat": False}})
        check("超管仅镜像指定平台（wechat）且显式不共享", st == 200 and b.get("code") == 0, str(b)[:160])
        st, b, _ = api(c, base, "GET", "/api/settings", token=atok)
        dm3 = b.get("data", {})
        check("指定平台镜像后共享已写入但该平台不共享",
              dm3.get("has_wechat_cookie_shared") is True and dm3.get("share_cookie_kinds", {}).get("wechat") is False,
              str({k: dm3.get(k) for k in ("has_wechat_cookie_shared", "share_cookie_kinds")}))
        st, b, _ = api(c, base, "GET", "/api/settings", token=otok)
        dm3b = b.get("data", {})
        check("显式不共享时普通用户视频号来源=none", dm3b.get("effective_wechat_cookie_source") == "none")
        # 普通用户镜像 → 403
        st, b, _ = api(c, base, "PUT", "/api/settings", token=otok, json={"mirror_admin_cookie_to_shared": True})
        check("普通用户调用镜像接口 → 403", st == 403, f"st={st}")
        # 恢复：四平台共享 Cookie 清空并重新写入 bili/quark 后开总开关（票据测试段不依赖 Cookie 状态）
        api(c, base, "PUT", "/api/settings", token=atok, json={"clear_cookie_shared": ["wechat"], "share_platform_cookies": True})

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
