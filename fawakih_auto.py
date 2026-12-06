import os
import threading
import requests
import time
from datetime import datetime
from flask import Flask

FIREBASE_URL = "https://chatapi-1ca71-default-rtdb.europe-west1.firebasedatabase.app/fawakih_live.json"
GAME_API_URL = "https://play.sweetngd.com/Webservers/Game/GameUserBetResult"

USER_ID = "407007923"
TOKEN = "F67C7AE7C72C4D88231FD212A8F49144"
START_ROUND = 242

# اجعلها True إذا أردت بقاء رقم الجولة ثابتاً عند START_ROUND دون تغييره تلقائياً
FIXED_ROUND = True

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 16; 2412DPC0AG Build/BP2A.250605.031.A3; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/158.0.8127.92 Mobile Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "X-Requested-With": "com.weieyu.yalla",
    "Referer": f"https://play.sweetngd.com/games/yallaFruitGame4/index.html?&t=1796521079866&p=2&v=31000&region=1&statusHeight=130&userid={USER_ID}&token={TOKEN}"
}

# مطابقة أرقام السيرفر (1-8) — عدّل ترتيب أي رقم إذا لاحظت اختلافه في سجل Termux
FRUIT_ID_MAP = {
    1: {"key": "Orange",     "ar": "برتقال", "mult": 5,  "weight": 22},
    2: {"key": "Lemon",      "ar": "ليمون",  "mult": 5,  "weight": 22},
    3: {"key": "Grapes",     "ar": "عنب",    "mult": 5,  "weight": 20},
    4: {"key": "Apple",      "ar": "تفاح",   "mult": 5,  "weight": 20},
    5: {"key": "Strawberry", "ar": "فراولة", "mult": 10, "weight": 9},
    6: {"key": "Mango",      "ar": "مانجو",  "mult": 15, "weight": 4},
    7: {"key": "Watermelon", "ar": "بطيخ",   "mult": 25, "weight": 2},
    8: {"key": "Cherry",     "ar": "كرز",    "mult": 45, "weight": 1}
}

history = []
logs = []
recorded_rounds = set()
current_bureauno = START_ROUND

app = Flask(__name__)

@app.route("/")
def index():
    return "OK", 200

def add_log(tag, msg):
    line = f"[{datetime.now().strftime('%H:%M:%S')}] [{tag}] {msg}"
    logs.append(line)
    if len(logs) > 25:
        logs.pop(0)
    print(line, flush=True)

def compute_predictions():
    recent = [h["fruit"] for h in history[-30:]]
    scores = {}
    for fid, info in FRUIT_ID_MAP.items():
        k = info["key"]
        gap = 0
        for item in reversed(recent):
            if item == k:
                break
            gap += 1
        # منع تكرار نفس الفاكهة 3 مرات متتالية وترجيح الفواكه المتأخرة في فئة 5x و 10x
        streak_penalty = 0.5 if (len(recent) >= 2 and recent[-1] == k and recent[-2] == k) else 1.0
        raw = (info["weight"] + (gap * (3.2 if info["mult"] <= 10 else 1.4))) * streak_penalty
        scores[k] = round(raw, 1)

    total = sum(scores.values()) or 1
    probs = {k: max(2, round((v / total) * 100)) for k, v in scores.items()}
    ranked = sorted(probs.items(), key=lambda x: x[1], reverse=True)
    return {
        "top_pick": ranked[0][0],
        "confidence": ranked[0][1],
        "backup_pick": ranked[1][0],
        "backup_conf": ranked[1][1],
        "scores": probs
    }

def sync_dashboard(status, err_code=None, err_msg=None, ping=0, hex_pkt=""):
    round_num = START_ROUND if FIXED_ROUND else (history[-1]["id"] + 1 if history else current_bureauno + 1)
    last = history[-1] if history else {"id": START_ROUND, "fruit": "Orange", "mult": 5}
    payload = {
        "status": status,
        "error_code": err_code,
        "error_msg": err_msg,
        "user_id": USER_ID,
        "target_host": "play.sweetngd.com [AUTO-SYNC]",
        "current_round": {
            "id": round_num,
            "last_winner": last["fruit"],
            "last_mult": last["mult"],
            "time": datetime.now().strftime("%H:%M:%S")
        },
        "prediction": compute_predictions(),
        "ping_ms": ping,
        "hex_packet": hex_pkt or f"4F 4B 20 42 55 52 45 41 55 {round_num}",
        "updated_at": datetime.now().strftime("%H:%M:%S"),
        "history": history[-18:],
        "logs": logs[-15:]
    }
    try:
        requests.patch(FIREBASE_URL, json=payload, timeout=4)
    except Exception as e:
        print("[-] Firebase Sync Error:", e, flush=True)

def fetch_round(b_no):
    date_prefix = datetime.now().strftime("%Y%m%d")
    params = {
        "bureauno": str(b_no),
        "bureaunoident": f"{date_prefix}{b_no}",
        "userid": USER_ID,
        "token": TOKEN
    }
    t0 = time.time()
    r = requests.get(GAME_API_URL, params=params, headers=HEADERS, timeout=5)
    ms = int((time.time() - t0) * 1000)
    return r.json(), ms

def process_round(target_no, silent=False):
    global current_bureauno
    if not FIXED_ROUND and target_no in recorded_rounds:
        return False
    res_json, ping_ms = fetch_round(target_no)
    code = str(res_json.get("code", ""))
    data = res_json.get("data") or {}

    if code == "1000" and data.get("betFruitId"):
        fid = int(data["betFruitId"])
        fruit_info = FRUIT_ID_MAP.get(fid, {"key": "Orange", "ar": f"ID_{fid}", "mult": 5})
        recorded_rounds.add(target_no)
        if not FIXED_ROUND:
            current_bureauno = max(current_bureauno, target_no)
        history.append({
            "id": target_no,
            "fruit": fruit_info["key"],
            "mult": fruit_info["mult"],
            "time": datetime.now().strftime("%H:%M:%S")
        })
        history.sort(key=lambda x: x["id"])
        hex_str = f"C8 10 00 ID:{fid:02d} RD:{target_no} MS:{ping_ms}"
        if not silent:
            add_log("WIN", f"#{target_no} -> [ID:{fid}] {fruit_info['key']} ({fruit_info['mult']}x)")
            sync_dashboard("ONLINE", ping=ping_ms, hex_pkt=hex_str)
        return True
    elif code and code != "1000" and not silent:
        msg = res_json.get("message") or f"Code {code}"
        add_log("ERR", f"API {code}: {msg}")
        sync_dashboard("BLOCKED", f"API_{code}", f"السيرفر رفض الطلب ({msg}) — قد يلزم تجديد التوكن.", ping_ms)
    return False

def run_tracker():
    add_log("BOOT", "Backfilling last 15 rounds for accurate probability matrix...")
    for r_no in range(max(1, START_ROUND - 14), START_ROUND + 1):
        try:
            process_round(r_no, silent=True)
        except Exception:
            pass
    add_log("OK", f"Loaded {len(history)} rounds into memory. Live tracking active!")
    sync_dashboard("ONLINE", ping=45)

    while True:
        try:
            if FIXED_ROUND:
                process_round(START_ROUND, silent=False)
            else:
                # فحص 3 جولات للأمام لضمان عدم تفويت أي جولة سريعة
                for offset in range(0, 4):
                    process_round(current_bureauno + offset, silent=False)
        except Exception as e:
            add_log("ERR", f"Net Glitch: {str(e)[:45]}")
        time.sleep(1.2)

if __name__ == "__main__":
    threading.Thread(target=run_tracker, daemon=True).start()
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
