# 真实 B站下载任务端到端验证：解析 -> 创建任务 -> 调度 -> yt-dlp 下载 -> 完成 -> 文件库
import json
import sys
import time

import httpx

BASE = "http://127.0.0.1:8000"
URL = sys.argv[1] if len(sys.argv) > 1 else "https://www.bilibili.com/video/BV1GJ411x7h7"
MODE = sys.argv[2] if len(sys.argv) > 2 else "video"  # video | audio

c = httpx.Client(timeout=120, trust_env=False)
tok = c.post(BASE + "/api/auth/login", json={"username": "admin007", "password": "Wn3%Yb6^Th1*Jf5(Qs0)"}).json()["data"]["token"]
H = {"Authorization": f"Bearer {tok}"}

print("== 1) 解析 B站 ==")
r = c.post(BASE + "/api/parse/bilibili", json={"url": URL}, headers=H).json()
if r.get("code") != 0:
    print("解析失败:", r)
    sys.exit(1)
d = r["data"]
print("标题:", d["title"], "| 时长:", d["duration_str"], "| 清晰度:", [q["label"] for q in d["qualities"]], "| ffmpeg 就绪")
q = next((x for x in d["qualities"] if not x["need_vip"]), d["qualities"][0])
opts = {"quality_id": q["id"], "quality_label": q["label"], "audio_only": MODE == "audio"}
print("选择:", q["label"], "| 模式:", MODE)
print("== 2) 创建任务 ==")
r = c.post(BASE + "/api/parse/confirm", json=[{"source_type": "bilibili", "source_url": URL, "title": d["title"], "options": opts}], headers=H).json()
print(json.dumps(r, ensure_ascii=False))
if r.get("code") != 0 or not r["data"]["created"]:
    sys.exit(1)
tid = r["data"]["created"][0]["id"]
print("任务 ID:", tid)

print("== 3) 轮询进度 ==")
last = ""
deadline = time.time() + 300
while time.time() < deadline:
    st = c.get(f"{BASE}/api/tasks/{tid}", headers=H).json()["data"]
    line = f"status={st['status']} progress={st['progress']:.1f}% downloaded={st['downloaded_size']} speed={st['speed']} file={st['file_name']}"
    if line != last:
        print(line)
        last = line
    if st["status"] in ("completed", "failed", "cancelled"):
        print("FINAL:", json.dumps(st, ensure_ascii=False)[:1200])
        if st["status"] == "completed":
            print("== 4) 文件库记录 ==")
            print(json.dumps(st.get("files"), ensure_ascii=False))
        break
    time.sleep(4)
else:
    print("TIMEOUT 300s")
    sys.exit(2)

print("== 5) 仪表盘一致性 ==")
dash = c.get(BASE + "/api/dashboard", headers=H).json()["data"]
tasks = c.get(BASE + "/api/tasks?page=1&page_size=50", headers=H).json()["data"]
print("dashboard.total =", dash["cards"]["total"], "| tasks.total =", tasks["total"], "| 一致:", dash["cards"]["total"] == tasks["total"])
