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

# اجعلها False للتتبع التلقائي للجولات الجديدة (موصى به)
FIXED_ROUND = False

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 16; 2412DPC0AG Build/BP2A.250605.031.A3; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/158.0.8127.92 Mobile Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "X-Requested-With": "com.weieyu.yalla",
    "Referer": f"https://play.sweetngd.com/games/yallaFruitGame4/index.html?&t=1796521079866&p=2&v=31000&region=1&statusHeight=130&userid={USER_ID}&token={TOKEN}"
}

# مطابقة أرقام السيرفر (1-8)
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
state_lock = threading.Lock()
http_session = requests.Session()

app = Flask(__name__)

@app.route("/")
def index():
    return "OK", 200

def add_log(tag, msg):
    line = f"[{datetime.now().strftime('%H:%M:%S')}] [{tag}] {msg}"
    with state_lock:
        logs.append(line)
        if len(logs) > 25:
            logs.pop(0)
    print(line, flush=True)

def compute_predictions():
    with state_lock:
        recent = [h["fruit"] for h in history[-30:]]
    scores = {}
    for fid, info in FRUIT_ID_MAP.items():
        k = info["key"]
        gap = 0
        for item in reversed(recent):
            if item == k:
                break
            gap += 1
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
    with state_lock:
        hist_copy = list(history[-18:])
        logs_copy = list(logs[-15:])
        cur_no = current_bureauno

    round_num = START_ROUND if FIXED_ROUND else (hist_copy[-1]["id"] + 1 if hist_copy else cur_no)
    last = hist_copy[-1] if hist_copy else {"id": round_num, "fruit": "Orange", "mult": 5}

    payload = {
        "status": status,
        "error_code": err_code or "",
        "error_msg": err_msg or "",
        "user_id": USER_ID,
        "target_host": "play.sweetngd.com [AUTO-SYNC]",
        "current_round": {
            "id": round_num,
            "last_winner": last["fruit"],
            "last_mult": last["mult"],
            "time": datetime.now().strftime("%H:%M:%S")
        },
        "prediction": compute_predictions(),
        "ping_ms": int(ping or 0),
        "hex_packet": hex_pkt or f"4F 4B 20 42 55 52 45 41 55 {round_num}",
        "updated_at": datetime.now().strftime("%H:%M:%S"),
        "history": hist_copy,
        "logs": logs_copy
    }
    try:
        http_session.patch(FIREBASE_URL, json=payload, timeout=5)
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
    r = http_session.get(GAME_API_URL, params=params, headers=HEADERS, timeout=6)
    ms = int((time.time() - t0) * 1000)
    try:
        data = r.json()
    except ValueError:
        data = {"code": f"HTTP_{r.status_code}", "message": r.text[:80]}
    return data, ms

def process_round(target_no, silent=False):
    global current_bureauno
    with state_lock:
        if not FIXED_ROUND and target_no in recorded_rounds:
            return False

    res_json, ping_ms = fetch_round(target_no)
    if not isinstance(res_json, dict):
        return False

    code = str(res_json.get("code", ""))
    data = res_json.get("data") or {}

    if code == "1000" and data.get("betFruitId") is not None:
        fid = int(data["betFruitId"])
        fruit_info = FRUIT_ID_MAP.get(fid, {"key": "Orange", "ar": f"ID_{fid}", "mult": 5})

        with state_lock:
            recorded_rounds.add(target_no)
            if not FIXED_ROUND:
                current_bureauno = max(current_bureauno, target_no + 1)
            entry = {
                "id": target_no,
                "fruit": fruit_info["key"],
                "mult": fruit_info["mult"],
                "time": datetime.now().strftime("%H:%M:%S")
            }
            if not any(item["id"] == target_no for item in history):
                history.append(entry)
                history.sort(key=lambda x: x["id"])

        hex_str = f"C8 10 00 ID:{fid:02d} RD:{target_no} MS:{ping_ms}"
        if not silent:
            add_log("WIN", f"#{target_no} -> [ID:{fid}] {fruit_info['key']} ({fruit_info['mult']}x)")
            sync_dashboard("ONLINE", ping=ping_ms, hex_pkt=hex_str)
        return True

    elif code and code != "1000" and not silent:
        msg = res_json.get("message") or f"Code {code}"
        add_log("ERR", f"API {code}: {msg}")
        sync_dashboard("BLOCKED", f"API_{code}", f"السيرفر رفض الطلب ({msg}) — تحقق من الجلسة أو التوكن.", ping_ms)
    return False

def run_tracker():
    global current_bureauno
    add_log("BOOT", "Backfilling last 15 rounds for accurate probability matrix...")
    for r_no in range(max(1, START_ROUND - 14), START_ROUND + 1):
        try:
            process_round(r_no, silent=True)
        except Exception:
            pass

    with state_lock:
        loaded_count = len(history)
    add_log("OK", f"Loaded {loaded_count} rounds into memory. Live tracking active!")
    sync_dashboard("ONLINE", ping=45)

    idle_cycles = 0
    while True:
        try:
            if FIXED_ROUND:
                process_round(START_ROUND, silent=False)
                time.sleep(1.5)
            else:
                found_any = False
                with state_lock:
                    base_no = current_bureauno

                # فحص الجولة الحالية والجولات القريبة للأمام
                for offset in range(-1, 5):
                    check_no = max(1, base_no + offset)
                    if process_round(check_no, silent=False):
                        found_any = True

                if found_any:
                    idle_cycles = 0
                else:
                    idle_cycles += 1
                    # إذا لم تظهر نتائج لعدة دورات، قفز قفزة صغيرة للأمام لاكتشاف الجولة الجارية
                    if idle_cycles % 8 == 0:
                        with state_lock:
                            current_bureauno += 5
                        sync_dashboard("ONLINE", ping=50)

                time.sleep(1.3)
        except Exception as e:
            add_log("ERR", f"Net Glitch: {str(e)[:45]}")
            time.sleep(2.0)

if __name__ == "__main__":
    threading.Thread(target=run_tracker, daemon=True).start()
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
