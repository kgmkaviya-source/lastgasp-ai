from flask import Flask, render_template_string, request, jsonify, Response
import os
import math
import time
import zlib
import struct
from datetime import datetime

app = Flask(__name__)

# உண்மையான 192x192 மற்றும் 512x512 PNG லோகோ (Chrome Install App & முகப்பு ஐகானுக்கு)
def make_png(size):
    raw = bytearray()
    center = size // 2
    r_inner = int(size * 0.28)
    r_ring1 = int(size * 0.34)
    r_ring2 = int(size * 0.42)
    for y in range(size):
        raw.append(0)
        for x in range(size):
            dx, dy = x - center, y - center
            dist = math.sqrt(dx*dx + dy*dy)
            if dist < r_inner:
                raw.extend([239, 68, 68, 255])    # சிவப்பு SOS மையம்
            elif r_ring1 < dist < r_ring2:
                raw.extend([56, 189, 248, 255])   # நீல AI ரேடார் வளையம்
            else:
                raw.extend([9, 13, 22, 255])      # கருப்பு-நீல பின்னணி
    def chunk(t, d):
        c = t + d
        return struct.pack('!I', len(d)) + c + struct.pack('!I', zlib.crc32(c) & 0xffffffff)
    ihdr = struct.pack('!IIBBBBB', size, size, 8, 6, 0, 0, 0)
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', ihdr) + chunk(b'IDAT', zlib.compress(bytes(raw))) + chunk(b'IEND', b'')

ICON_192 = make_png(192)
ICON_512 = make_png(512)

users_db = {}
call_tracker = {}
active_alert = None
import requests

# உங்கள் Green-API விவரங்களை இங்கே போடவும்
ID_INSTANCE = "710722864487"
API_TOKEN = "346255aaad5941a5bbe4c99b1acd1c3cf467e4897e25492b9b"


def send_whatsapp(phone, message):
    clean_phone = str(phone).replace("+", "").replace(" ", "")
    if len(clean_phone) == 10:
        clean_phone = "91" + clean_phone

    url = (
        f"https://green-api.com{ID_INSTANCE}/sendMessage/{API_TOKEN}"
    )
    payload = {"chatId": f"{clean_phone}@c.us", "message": message}
    return requests.post(url, json=payload).json()

def calc_distance(lat1, lon1, lat2, lon2):
    R = 6371000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp/2)**2 + math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
    return R * (2 * math.atan2(math.sqrt(a), math.sqrt(1 - a)))

@app.route('/manifest.json')
def manifest():
    return jsonify({
        "name": "LastGasp AI",
        "short_name": "LastGasp AI",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#090d16",
        "theme_color": "#ef4444",
        "icons": [
            {"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"}
        ]
    })

@app.route('/icon-192.png')
def icon_192():
    return Response(ICON_192, mimetype='image/png')

@app.route('/icon-512.png')
def icon_512():
    return Response(ICON_512, mimetype='image/png')

@app.route('/sw.js')
def sw():
    return Response("self.addEventListener('fetch', e => e.respondWith(fetch(e.request)));", mimetype='application/javascript')

@app.route('/')
def home():
    base_dir = os.path.dirname(os.path.abspath(__file__))
    for root, dirs, files in os.walk(base_dir):
        for file in files:
            if file.lower().startswith('index.htm'):
                with open(os.path.join(root, file), 'r', encoding='utf-8') as f:
                    return render_template_string(f.read())
    return "Error: index.html not found!"

@app.route('/api/sync', methods=['POST'])
def sync():
    data = request.json
    dev_id = data.get('device_id')
    lat, lon = data.get('lat'), data.get('lon')
    bat = data.get('battery', 100)
    now_ts = time.time()

    if dev_id not in users_db:
        users_db[dev_id] = {"lat": lat, "lon": lon, "battery": bat, "last_seen": now_ts, "photo": None}
    else:
        if lat and lon:
            users_db[dev_id]["lat"] = lat
            users_db[dev_id]["lon"] = lon
        users_db[dev_id]["battery"] = bat
        users_db[dev_id]["last_seen"] = now_ts
        if data.get('photo'):
            users_db[dev_id]["photo"] = data.get('photo')

    online_others = [k for k, v in users_db.items() if k != dev_id and (now_ts - v["last_seen"]) <= 15]
    return jsonify({"ok": True, "nearby_count": len(online_others), "alert": active_alert})

@app.route('/voice_webhook', methods=['POST', 'GET'])
def voice_webhook():
    global active_alert
    caller = request.values.get('From', 'Caller')
    speech = request.values.get('SpeechResult', '').lower()
    now_ts = time.time()

    offline_users = [k for k, v in users_db.items() if (now_ts - v["last_seen"]) > 12 or v["battery"] <= 5]
    if not offline_users:
        return Response('<?xml version="1.0" encoding="UTF-8"?><Response><Reject/></Response>', mimetype='text/xml')

    target_user_id = offline_users[0]
    target_data = users_db[target_user_id]

    count = call_tracker.get(caller, 0) + 1
    call_tracker[caller] = count

    if count < 2 and not speech:
        return Response('<?xml version="1.0" encoding="UTF-8"?><Response><Say language="ta-IN">பயனர் போன் சுவிட்ச் ஆஃப் ஆகியுள்ளது. அவசரம் என்றால் மீண்டும் அழைக்கவும்.</Say><Hangup/></Response>', mimetype='text/xml')

    if not speech:
        twiml = '''<?xml version="1.0" encoding="UTF-8"?>
        <Response>
            <Gather input="speech" action="/voice_webhook" language="ta-IN" timeout="5">
                <Say language="ta-IN">வணக்கம், இவர் போன் சுவிட்ச் ஆஃப் ஆகியுள்ளது. கடைசி லொகேஷன் பதிவாகியுள்ளது. லொகேஷன் அனுப்பவா, அவசரமாகப் பேச வேண்டுமா, இல்லை ஆபத்தா என்று சொல்லவும்.</Say>
            </Gather>
        </Response>'''
        return Response(twiml, mimetype='text/xml')

    if any(w in speech for w in ['காணோம்', 'கடத்', 'ஆபத்து', 'போலீஸ்', 'emergency']):
        return Response('<?xml version="1.0" encoding="UTF-8"?><Response><Say language="ta-IN">தீவிர ஆபத்து உறுதி செய்யப்பட்டது. 112 போலீஸ் ஸ்டேஷன் ஹெல்ப்லைனுக்கு அழைப்பு இணைக்கப்படுகிறது.</Say><Dial>112</Dial></Response>', mimetype='text/xml')

    if any(w in speech for w in ['பேசணும்', 'அவசரம்', 'talk']):
        nearby = []
        for dev_id, u in users_db.items():
            if dev_id != target_user_id and (now_ts - u["last_seen"]) <= 15 and u["lat"] and target_data["lat"]:
                d = calc_distance(target_data["lat"], target_data["lon"], u["lat"], u["lon"])
                if d <= 15.0:
                    nearby.append((d, dev_id))
        nearby.sort(key=lambda x: x[0])
        if nearby:
            dist, helper_id = nearby[0]
            active_alert = {"id": str(time.time()), "target": helper_id, "msg": f"🚨 அவசர அழைப்பு! {dist:.1f}m அருகில் உள்ளவரின் பெற்றோர் பேச விரும்புகிறார்கள்!"}
            return Response('<?xml version="1.0" encoding="UTF-8"?><Response><Say language="ta-IN">15 மீட்டருக்குள் இருக்கும் ஆப் யூசருக்கு அழைப்பு இணைக்கப்பட்டுவிட்டது.</Say></Response>', mimetype='text/xml')

    return Response('<?xml version="1.0" encoding="UTF-8"?><Response><Say language="ta-IN">கடைசி லொகேஷன் லிங்க் உங்கள் வாட்ஸ்அப்பிற்கு அனுப்பப்பட்டுவிட்டது.</Say></Response>', mimetype='text/xml')

if __name__ == '__main__':
    port = int(os.environ.get("PORT", 5000))
    app.run(host='0.0.0.0', port=port)

