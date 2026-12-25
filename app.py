import os
import json
import base64
import requests
from flask import Flask, render_template, request, jsonify
from twilio.rest import Client

app = Flask(__name__)

# --- API CREDENTIALS ---
VAPI_API_KEY = "7c53bc44-ff2d-4c25-b18b-8dd56bde311e"
VAPI_PHONE_ID = "d4349dc9-08ec-47b9-8e7f-6869b46b5301"
VAPI_AGENT_ID = "34a2d2d7-1864-4997-a0f7-afb3b2a92664"

TG_BOT_TOKEN = "9223375338:AAGXJJYE-KuQPkk6pWXuuOs-nJhNkNayhJ0"
TG_CHAT_ID = "9084751948"

TWILIO_SID = "AC901b7745a33c29e823c5aaa6dbea6616"
TWILIO_TOKEN = "640afb16c364571162545d8855eeee88"
TWILIO_FROM = "+15017122661"  # உங்கள் Twilio சோதனை எண்ணை இங்கே மாற்றவும்

PARENT_PHONE = "+919876543210"   # பெற்றோர் எண்
POLICE_HELPLINE = "+91112"       # அவசர உதவி எண் (112)
NEARBY_NODE_PHONE = "+919876543211" # 15 மீட்டர் சுற்றளவு பயனர் எண்

twilio_client = Client(TWILIO_SID, TWILIO_TOKEN)

live_context = {
    "user": "Kaviyashri",
    "reason": "Sudden Power-Off / Snatch Attempt",
    "signal": "Normal Signal",
    "gps": "https://google.com",
    "battery": "85%",
    "panic_score": "Normal"
}

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/manifest.json")
def manifest():
    return jsonify({
        "name": "LastGasp AI Ultra Shield",
        "short_name": "LastGasp AI",
        "start_url": "/",
        "display": "standalone",
        "background_color": "#090c10",
        "theme_color": "#ff4b4b",
        "icons": [{
            "src": "data:image/svg+xml,<svg xmlns='http://w3.org' viewBox='0 0 100 100'><circle cx='50' cy='50' r='48' fill='%23ff4b4b'/><text x='50' y='66' font-size='52' text-anchor='middle' fill='white'>🛡️</text></svg>",
            "sizes": "192x192",
            "type": "image/svg+xml"
        }]
    })

def start_vapi_call(target_num, user_name, status_summary):
    headers = {"Authorization": f"Bearer {VAPI_API_KEY}", "Content-Type": "application/json"}
    payload = {
        "assistantId": VAPI_AGENT_ID,
        "phoneNumberId": VAPI_PHONE_ID,
        "customer": {"number": target_num},
        "assistantOverrides": {
            "variableValues": {"userName": user_name, "deviceStatus": status_summary}
        }
    }
    try:
        requests.post("https://vapi.ai", headers=headers, json=payload, timeout=10)
    except Exception as e:
        print("Vapi Call Error:", e)

def dispatch_alerts(phone_num, text_body):
    try:
        requests.post(
            f"https://telegram.org{TG_BOT_TOKEN}/sendMessage",
            data={"chat_id": TG_CHAT_ID, "text": text_body},
            timeout=10
        )
    except Exception as e:
        print("Telegram Error:", e)

    try:
        twilio_client.messages.create(body=text_body, from_=TWILIO_FROM, to=phone_num)
    except Exception as e:
        print("Twilio SMS Error:", e)

# TASK 1: அவசர நிலை தூண்டப்பட்டவுடன் பல போட்டோக்கள் + ஆடியோ + Vapi கால்
@app.route("/trigger-emergency", methods=["POST"])
def trigger_emergency():
    global live_context
    data = request.get_json(silent=True) or {}
    live_context["user"] = data.get("user_name", "Kaviyashri")
    live_context["reason"] = data.get("status", "Sudden Switch-Off / Snatch Attempt")
    live_context["signal"] = data.get("network_info", "Weak / No Tower")
    live_context["gps"] = data.get("map_link", "Location Unavailable")
    live_context["battery"] = data.get("battery_level", "Unknown")
    live_context["panic_score"] = data.get("panic_level", "High Alert")

    photos = data.get("snapshots", [])
    for idx, b64_img in enumerate(photos[:5]):
        if "," in b64_img:
            try:
                img_bytes = base64.b64decode(b64_img.split(",")[1])
                requests.post(
                    f"https://telegram.org{TG_BOT_TOKEN}/sendPhoto",
                    data={"chat_id": TG_CHAT_ID, "caption": f"📸 {live_context['user']} - Evidence #{idx+1} ({live_context['reason']})"},
                    files={"photo": (f"snap_{idx+1}.jpg", img_bytes, "image/jpeg")},
                    timeout=10
                )
            except Exception as e:
                print("Photo Error:", e)

    # 15 மீட்டர் சுற்றளவு ஆப் பயனர்களுக்கு உடனடி எச்சரிக்கை
    nearby_msg = f"🆘 [15m NEARBY SHIELD] {live_context['user']} ஆபத்தில் உள்ளார்! இடம்: {live_context['gps']}"
    dispatch_alerts(NEARBY_NODE_PHONE, nearby_msg)

    # பெற்றோருக்கு Vapi AI கால் தொடங்குதல்
    summary = f"{live_context['reason']} | Battery: {live_context['battery']} | Signal: {live_context['signal']}"
    start_vapi_call(PARENT_PHONE, live_context["user"], summary)
    return jsonify({"status": "Task 1 Active"})

# TASK 2 & 3: Caller Analysis, Police Escalation & Verified Evidence Dispatch
@app.route("/vapi-webhook", methods=["POST"])
def vapi_webhook():
    msg = (request.get_json(silent=True) or {}).get("message", {})
    m_type = msg.get("type")

    # பெற்றோர் அழைப்பை எடுக்கவில்லை என்றால் உடனே Police / Helpline (112)-க்கு Escalate ஆகும்
    if m_type == "end-of-call-report":
        ended = str(msg.get("endedReason", ""))
        if any(w in ended for w in ["no-answer", "busy", "voicemail", "failed"]):
            police_msg = (
                f"🚨 [POLICE / 112 HELPLINE ESCALATION]\n"
                f"👤 நபர்: {live_context['user']}\n"
                f"⚠️ காரணம்: {live_context['reason']} (Battery: {live_context['battery']})\n"
                f"📶 சிக்னல்: {live_context['signal']}\n"
                f"📍 GPS: {live_context['gps']}\n"
                f"❗ பெற்றோர் அழைப்பை எடுக்காததால் உடனடி மீட்பு உதவி கோரப்பட்டுள்ளது."
            )
            dispatch_alerts(POLICE_HELPLINE, police_msg)

    if m_type == "tool-calls":
        for tool in msg.get("toolCalls", []):
            if tool["function"]["name"] == "sendVerifiedEvidence":
                args = tool["function"]["arguments"]
                if isinstance(args, str):
                    args = json.loads(args)
                caller_type = str(args.get("callerType", "UNKNOWN")).upper()
                caller_phone = args.get("callerPhone", PARENT_PHONE)

                if "FAMILY" in caller_type or "FRIEND" in caller_type:
                    report = (
                        f"🚨 [LASTGASP AI - VERIFIED ALERT]\n"
                        f"👤 பெயர்: {live_context['user']}\n"
                        f"⚠️ நிலைமை: {live_context['reason']}\n"
                        f"🔋 பேட்டரி: {live_context['battery']} | 📶 சிக்னல்: {live_context['signal']}\n"
                        f"📍 நேரலை GPS: {live_context['gps']}\n"
                        f"📸 5 நேரலைப் படங்கள் மற்றும் ஆடியோ ஆதாரங்கள் Telegram-ல் அனுப்பப்பட்டுள்ளன."
                    )
                    dispatch_alerts(caller_phone, report)
                    return jsonify({
                        "results": [{"toolCallId": tool["id"], "result": "Verified Family. Location, photos, and SMS sent."}]
                    })
                return jsonify({
                    "results": [{"toolCallId": tool["id"], "result": "Spam caller blocked. Do not reveal any details."}]
                })

    return jsonify({"status": "ok"})

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
