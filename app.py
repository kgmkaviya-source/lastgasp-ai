"""LastGasp AI - emergency alert app with a shareable evidence link.

Every alert stores its location, photos and voice note on the server and the
SMS / Telegram message carries a link to that evidence page.
"""

import base64
import json
import os
import re
import secrets
import time
from datetime import datetime, timezone

import requests
from flask import Flask, abort, jsonify, render_template, request, send_from_directory

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("DATA_DIR") or os.path.join(APP_DIR, "data")
EVIDENCE_DIR = os.path.join(DATA_DIR, "evidence")
os.makedirs(EVIDENCE_DIR, exist_ok=True)

TELEGRAM_API = "https://api.telegram.org"
TWILIO_API = "https://api.twilio.com/2010-04-01"
VAPI_API = "https://api.vapi.ai"

TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{6,32}$")
MEDIA_RE = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
EXTENSIONS = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "audio/webm": "webm",
    "audio/ogg": "ogg",
    "audio/mp4": "m4a",
    "audio/mpeg": "mp3",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
}

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 30 * 1024 * 1024


def cfg(name):
    return (os.environ.get(name) or "").strip()


def telegram_ready():
    return bool(cfg("TELEGRAM_BOT_TOKEN") and cfg("TELEGRAM_CHAT_ID"))


def sms_ready():
    return bool(
        cfg("TWILIO_ACCOUNT_SID") and cfg("TWILIO_AUTH_TOKEN") and cfg("TWILIO_FROM_NUMBER")
    )


def voice_ready():
    return bool(
        cfg("VAPI_API_KEY") and cfg("VAPI_PHONE_NUMBER_ID") and cfg("VAPI_AGENT_ID")
    )


def public_base_url():
    """Public origin the recipient can open. Preview host is passed in by compose."""
    suffix = cfg("BASE44_PUBLIC_HOST_SUFFIX")
    if suffix:
        return "https://3000-%s" % suffix
    configured = cfg("PUBLIC_BASE_URL").rstrip("/")
    if configured:
        return configured
    proto = request.headers.get("X-Forwarded-Proto") or request.scheme
    host = request.headers.get("X-Forwarded-Host") or request.host
    return "%s://%s" % (proto, host)


def evidence_url(token):
    return "%s/e/%s" % (public_base_url(), token)


def now_iso():
    return datetime.now(timezone.utc).astimezone().strftime("%d %b %Y, %I:%M:%S %p")


# --- evidence storage -------------------------------------------------------


def record_dir(token):
    if not TOKEN_RE.match(token or ""):
        abort(404)
    return os.path.join(EVIDENCE_DIR, token)


def record_path(token):
    return os.path.join(record_dir(token), "record.json")


def load_record(token):
    path = record_path(token)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def save_record(rec):
    folder = record_dir(rec["token"])
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "record.json"), "w", encoding="utf-8") as handle:
        json.dump(rec, handle, ensure_ascii=False, indent=2)


def latest_record():
    newest, newest_mtime = None, 0
    for token in os.listdir(EVIDENCE_DIR):
        path = os.path.join(EVIDENCE_DIR, token, "record.json")
        if not os.path.exists(path):
            continue
        mtime = os.path.getmtime(path)
        if mtime > newest_mtime:
            with open(path, encoding="utf-8") as handle:
                newest, newest_mtime = json.load(handle), mtime
    return newest


def decode_data_url(value):
    if not isinstance(value, str) or not value.startswith("data:"):
        return None, None
    header, _, payload = value.partition(",")
    mime = header[5:].split(";")[0].strip().lower()
    try:
        return base64.b64decode(payload), mime
    except Exception:
        return None, None


def store_media(token, kind, data_url):
    raw, mime = decode_data_url(data_url)
    if not raw:
        return None
    ext = EXTENSIONS.get(mime, "bin")
    media_id = "%s_%d_%s.%s" % (kind, int(time.time() * 1000), secrets.token_hex(2), ext)
    folder = record_dir(token)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, media_id), "wb") as handle:
        handle.write(raw)
    return {
        "id": media_id,
        "kind": kind,
        "mime": mime,
        "bytes": len(raw),
        "added": now_iso(),
    }


def normalise_guardians(value):
    if isinstance(value, str):
        value = re.split(r"[,;\s]+", value)
    numbers = []
    for raw in value or []:
        digits = re.sub(r"[^\d+]", "", str(raw))
        if digits.startswith("00"):
            digits = "+" + digits[2:]
        if len(re.sub(r"\D", "", digits)) >= 8 and digits not in numbers:
            numbers.append(digits)
    fallback = cfg("PARENT_PHONE")
    if fallback and fallback not in numbers:
        numbers.append(fallback)
    return numbers[:5]


def mask_number(number):
    digits = re.sub(r"\D", "", number)
    return "•••%s" % digits[-4:] if len(digits) >= 4 else number


def location_of(payload):
    lat = payload.get("latitude")
    lon = payload.get("longitude")
    map_link = (payload.get("map_link") or "").strip()
    if lat is not None and lon is not None:
        try:
            lat, lon = float(lat), float(lon)
            label = "%.5f, %.5f" % (lat, lon)
            accuracy = payload.get("accuracy")
            if accuracy:
                label += " (±%d m)" % int(float(accuracy))
            if not map_link.startswith("http"):
                map_link = "https://www.google.com/maps?q=%.6f,%.6f" % (lat, lon)
            return {"label": label, "map_link": map_link, "latitude": lat, "longitude": lon}
        except (TypeError, ValueError):
            pass
    if map_link.startswith("http"):
        return {"label": "Map link shared", "map_link": map_link, "latitude": None, "longitude": None}
    return {"label": "Location unavailable", "map_link": "", "latitude": None, "longitude": None}


def alert_text(rec, link):
    loc = rec["location"]
    lines = [
        "🚨 LASTGASP AI — VERIFIED ALERT",
        "👤 %s%s" % (rec["user"], " (%s)" % rec["blood"] if rec.get("blood") else ""),
        "⚠️ %s" % rec["reason"],
        "🔋 %s | 📶 %s" % (rec["battery"], rec["network"]),
        "📍 %s" % loc["label"],
    ]
    if loc["map_link"]:
        lines.append("🗺️ %s" % loc["map_link"])
    lines.append("📸 %d photos • 🎙️ %d voice notes" % (len(rec["photos"]), len(rec["audio"])))
    lines.append("🔗 Evidence: %s" % link)
    lines.append("🕒 %s" % rec["created_display"])
    return "\n".join(lines)


# --- outbound channels ------------------------------------------------------


def telegram_call(method, data=None, files=None):
    if not telegram_ready():
        return False, "Telegram not connected"
    try:
        response = requests.post(
            "%s/bot%s/%s" % (TELEGRAM_API, cfg("TELEGRAM_BOT_TOKEN"), method),
            data=data or {},
            files=files,
            timeout=25,
        )
    except requests.RequestException as exc:
        return False, "network error: %s" % exc
    if response.status_code == 200 and response.json().get("ok"):
        return True, "delivered"
    try:
        return False, "Telegram error: %s" % response.json().get("description", response.text[:120])
    except ValueError:
        return False, "Telegram error: HTTP %s" % response.status_code


def send_telegram_text(text):
    return telegram_call("sendMessage", {"chat_id": cfg("TELEGRAM_CHAT_ID"), "text": text})


def send_telegram_file(token, media, caption):
    path = os.path.join(record_dir(token), media["id"])
    if not os.path.exists(path):
        return False, "file missing"
    method = "sendPhoto" if media["kind"] == "photo" else (
        "sendVoice" if media["mime"] == "audio/ogg" else "sendAudio"
    )
    field = {"sendPhoto": "photo", "sendVoice": "voice", "sendAudio": "audio"}[method]
    with open(path, "rb") as handle:
        return telegram_call(
            method,
            {"chat_id": cfg("TELEGRAM_CHAT_ID"), "caption": caption},
            {field: (media["id"], handle, media["mime"] or "application/octet-stream")},
        )


def send_sms(number, body):
    if not sms_ready():
        return False, "Twilio not connected"
    try:
        response = requests.post(
            "%s/Accounts/%s/Messages.json" % (TWILIO_API, cfg("TWILIO_ACCOUNT_SID")),
            auth=(cfg("TWILIO_ACCOUNT_SID"), cfg("TWILIO_AUTH_TOKEN")),
            data={"From": cfg("TWILIO_FROM_NUMBER"), "To": number, "Body": body},
            timeout=25,
        )
    except requests.RequestException as exc:
        return False, "network error: %s" % exc
    if response.status_code in (200, 201):
        return True, "delivered to Twilio"
    try:
        return False, "Twilio error: %s" % response.json().get("message", "")[:160]
    except ValueError:
        return False, "Twilio error: HTTP %s" % response.status_code


def start_voice_call(number, rec):
    if not voice_ready():
        return False, "Vapi not connected"
    payload = {
        "assistantId": cfg("VAPI_AGENT_ID"),
        "phoneNumberId": cfg("VAPI_PHONE_NUMBER_ID"),
        "customer": {"number": number},
        "assistantOverrides": {
            "variableValues": {
                "userName": rec["user"],
                "deviceStatus": "%s | Battery %s | Signal %s | %s"
                % (rec["reason"], rec["battery"], rec["network"], rec["location"]["label"]),
                "evidenceLink": evidence_url(rec["token"]),
            }
        },
    }
    try:
        response = requests.post(
            "%s/call" % VAPI_API,
            headers={"Authorization": "Bearer %s" % cfg("VAPI_API_KEY")},
            json=payload,
            timeout=25,
        )
    except requests.RequestException as exc:
        return False, "network error: %s" % exc
    if response.status_code in (200, 201):
        return True, "call started"
    return False, "Vapi error: %s" % response.text[:160]


def dispatch_alert(rec):
    link = evidence_url(rec["token"])
    text = alert_text(rec, link)
    deliveries = []

    if telegram_ready():
        ok, detail = send_telegram_text(text)
        deliveries.append(
            {"channel": "Telegram", "target": mask_number(cfg("TELEGRAM_CHAT_ID")), "ok": ok, "detail": detail}
        )
        for index, photo in enumerate(rec["photos"][:3]):
            ok, detail = send_telegram_file(
                rec["token"], photo, "📸 Evidence #%d — %s (%s)" % (index + 1, rec["user"], rec["reason"])
            )
            deliveries.append(
                {"channel": "Telegram photo", "target": photo["id"], "ok": ok, "detail": detail}
            )
        for audio in rec["audio"][:2]:
            ok, detail = send_telegram_file(rec["token"], audio, "🎙️ Voice evidence — %s" % rec["user"])
            deliveries.append(
                {"channel": "Telegram voice", "target": audio["id"], "ok": ok, "detail": detail}
            )
    else:
        deliveries.append({"channel": "Telegram", "target": "—", "ok": False, "detail": "Telegram not connected"})

    if sms_ready():
        for number in rec["guardians"]:
            ok, detail = send_sms(number, text)
            deliveries.append(
                {"channel": "SMS", "target": mask_number(number), "ok": ok, "detail": detail}
            )
    else:
        deliveries.append({"channel": "SMS", "target": "—", "ok": False, "detail": "Twilio not connected"})

    if voice_ready() and rec["guardians"]:
        ok, detail = start_voice_call(rec["guardians"][0], rec)
        deliveries.append(
            {"channel": "Voice call", "target": mask_number(rec["guardians"][0]), "ok": ok, "detail": detail}
        )
    return deliveries


# --- routes -----------------------------------------------------------------


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/manifest.json")
def manifest():
    return jsonify(
        {
            "name": "LastGasp AI Ultra Shield",
            "short_name": "LastGasp AI",
            "start_url": "/",
            "display": "standalone",
            "background_color": "#090c10",
            "theme_color": "#ff4b4b",
            "icons": [
                {
                    "src": "data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><circle cx='50' cy='50' r='48' fill='%23ff4b4b'/><text x='50' y='66' font-size='52' text-anchor='middle' fill='white'>🛡️</text></svg>",
                    "sizes": "192x192",
                    "type": "image/svg+xml",
                }
            ],
        }
    )


@app.route("/api/status")
def api_status():
    return jsonify(
        {
            "telegram": telegram_ready(),
            "sms": sms_ready(),
            "voice": voice_ready(),
            "guardian_default": mask_number(cfg("PARENT_PHONE")) if cfg("PARENT_PHONE") else "",
            "evidence_base": public_base_url(),
        }
    )


@app.route("/api/otp/request", methods=["POST"])
def api_otp_request():
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip()
    if "@" not in email:
        return jsonify({"ok": False, "error": "சரியான மின்னஞ்சலை உள்ளிடவும்"}), 400
    code = "%06d" % secrets.randbelow(1000000)
    OTP_STORE[email.lower()] = {"code": code, "expires": time.time() + 300}
    if telegram_ready():
        ok, detail = send_telegram_text("LastGasp AI verification code: %s (valid 5 minutes)" % code)
        if ok:
            return jsonify({"ok": True, "delivery": "telegram", "hint": "OTP உங்கள் Telegram-க்கு அனுப்பப்பட்டது"})
        return jsonify({"ok": False, "error": detail}), 502
    if sms_ready() and cfg("PARENT_PHONE"):
        ok, detail = send_sms(cfg("PARENT_PHONE"), "LastGasp AI verification code: %s" % code)
        if ok:
            return jsonify({"ok": True, "delivery": "sms", "hint": "OTP %s எண்ணுக்கு அனுப்பப்பட்டது" % mask_number(cfg("PARENT_PHONE"))})
        return jsonify({"ok": False, "error": detail}), 502
    return jsonify(
        {
            "ok": True,
            "delivery": "screen",
            "demo": True,
            "code": code,
            "hint": "SMS / Telegram இன்னும் இணைக்கப்படவில்லை — OTP இங்கேயே காட்டப்படுகிறது",
        }
    )


@app.route("/api/otp/verify", methods=["POST"])
def api_otp_verify():
    data = request.get_json(silent=True) or {}
    email = (data.get("email") or "").strip().lower()
    entry = OTP_STORE.get(email)
    if not entry or entry["expires"] < time.time():
        return jsonify({"ok": False, "error": "OTP காலாவதியானது, மீண்டும் அனுப்பவும்"}), 400
    if str(data.get("code", "")).strip() != entry["code"]:
        return jsonify({"ok": False, "error": "தவறான OTP"}), 400
    OTP_STORE.pop(email, None)
    return jsonify({"ok": True})


@app.route("/api/emergency", methods=["POST"])
def api_emergency():
    payload = request.get_json(silent=True)
    if payload is None:
        try:
            payload = json.loads(request.get_data(as_text=True) or "{}")
        except ValueError:
            payload = {}

    token = secrets.token_urlsafe(8).replace("=", "")
    rec = {
        "token": token,
        "user": (payload.get("user_name") or "LastGasp user").strip()[:60],
        "blood": (payload.get("blood_group") or "").strip()[:12],
        "reason": (payload.get("status") or "Emergency SOS").strip()[:120],
        "battery": (payload.get("battery_level") or "Unknown").strip()[:24],
        "network": (payload.get("network_info") or "Unknown").strip()[:40],
        "location": location_of(payload),
        "guardians": normalise_guardians(payload.get("guardians")),
        "photos": [],
        "audio": [],
        "notes": [],
        "created": time.time(),
        "created_display": now_iso(),
        "deliveries": [],
    }
    for snapshot in (payload.get("snapshots") or [])[:6]:
        media = store_media(token, "photo", snapshot)
        if media:
            rec["photos"].append(media)
    audio = store_media(token, "audio", payload.get("audio"))
    if audio:
        rec["audio"].append(audio)
    if payload.get("note"):
        rec["notes"].append({"text": str(payload["note"])[:400], "added": now_iso()})

    rec["deliveries"] = dispatch_alert(rec)
    save_record(rec)
    LIVE.update(
        {
            "user": rec["user"],
            "reason": rec["reason"],
            "battery": rec["battery"],
            "network": rec["network"],
            "location": rec["location"]["label"],
            "map_link": rec["location"]["map_link"],
            "token": token,
        }
    )
    return jsonify(
        {
            "ok": True,
            "token": token,
            "evidence_url": evidence_url(token),
            "photos": len(rec["photos"]),
            "audio": len(rec["audio"]),
            "deliveries": rec["deliveries"],
            "message": alert_text(rec, evidence_url(token)),
        }
    )


@app.route("/api/evidence/<token>/media", methods=["POST"])
def api_evidence_media(token):
    rec = load_record(token)
    if not rec:
        abort(404)
    payload = request.get_json(silent=True) or {}
    added = []
    for snapshot in (payload.get("snapshots") or [])[:3]:
        media = store_media(token, "photo", snapshot)
        if media:
            rec["photos"].append(media)
            added.append(media)
    audio = store_media(token, "audio", payload.get("audio"))
    if audio:
        rec["audio"].append(audio)
        added.append(audio)
    if payload.get("note"):
        rec["notes"].append({"text": str(payload["note"])[:400], "added": now_iso()})
    save_record(rec)

    for media in added:
        if media["kind"] == "audio" and telegram_ready():
            send_telegram_file(token, media, "🎙️ Voice evidence added — %s" % rec["user"])
        if media["kind"] == "photo" and telegram_ready():
            send_telegram_file(token, media, "📸 Photo evidence added — %s" % rec["user"])
    return jsonify(
        {
            "ok": True,
            "photos": len(rec["photos"]),
            "audio": len(rec["audio"]),
            "evidence_url": evidence_url(token),
        }
    )


@app.route("/api/evidence/<token>")
def api_evidence(token):
    rec = load_record(token)
    if not rec:
        abort(404)
    return jsonify(rec)


@app.route("/e/<token>")
def evidence_page(token):
    rec = load_record(token)
    if not rec:
        abort(404)
    return render_template("evidence.html", rec=rec, link=evidence_url(token))


@app.route("/e/<token>/media/<media_id>")
def evidence_media(token, media_id):
    if not MEDIA_RE.match(media_id):
        abort(404)
    return send_from_directory(record_dir(token), media_id)


@app.route("/api/simulate-call", methods=["POST"])
def api_simulate_call():
    payload = request.get_json(silent=True) or {}
    step = str(payload.get("step", "1"))
    rec = load_record(payload.get("token") or "") if payload.get("token") else None
    if not rec:
        rec = latest_record()
    if step == "1":
        context = LIVE
        reply = (
            "வணக்கம், நான் %s தான் பேசுகிறேன். என்னோட பேட்டரி %s, சிக்னல் %s, "
            "இப்போ இருக்கிற இடம் %s. கவலைப்படாதீங்க, நான் பாதுகாப்பா இருக்கேன்."
            % (
                context.get("user", "LastGasp user"),
                context.get("battery", "unknown"),
                context.get("network", "unknown"),
                context.get("location", "unknown"),
            )
        )
        return jsonify({"ok": True, "reply": reply, "voice_ready": voice_ready()})
    if step == "2":
        if not rec:
            return jsonify({"ok": False, "error": "முதலில் ஒரு alert அனுப்பவும்"}), 400
        message = (
            "🚨 [POLICE / 112 ESCALATION]\n"
            "👤 %s\n⚠️ %s\n🔋 %s | 📶 %s\n📍 %s\n🔗 %s"
            % (
                rec["user"],
                rec["reason"],
                rec["battery"],
                rec["network"],
                rec["location"]["label"],
                evidence_url(rec["token"]),
            )
        )
        results = []
        if telegram_ready():
            ok, detail = send_telegram_text(message)
            results.append({"channel": "Telegram", "ok": ok, "detail": detail})
        for number in rec["guardians"]:
            ok, detail = send_sms(number, message)
            results.append({"channel": "SMS %s" % mask_number(number), "ok": ok, "detail": detail})
        if not results:
            return jsonify({"ok": False, "error": "SMS / Telegram இன்னும் இணைக்கப்படவில்லை", "results": []})
        return jsonify({"ok": True, "results": results})
    if step == "3":
        if not rec:
            return jsonify({"ok": False, "error": "முதலில் ஒரு alert அனுப்பவும்"}), 400
        results = dispatch_alert(rec)
        rec["deliveries"] = results
        save_record(rec)
        return jsonify({"ok": True, "results": results, "evidence_url": evidence_url(rec["token"])})
    return jsonify({"ok": False, "error": "unknown step"}), 400


@app.route("/vapi-webhook", methods=["POST"])
def vapi_webhook():
    message = (request.get_json(silent=True) or {}).get("message", {})
    message_type = message.get("type")
    rec = latest_record()

    if message_type == "end-of-call-report" and rec:
        ended = str(message.get("endedReason", ""))
        if any(word in ended for word in ["no-answer", "busy", "voicemail", "failed"]):
            text = (
                "🚨 [POLICE / 112 HELPLINE ESCALATION]\n"
                "👤 %s\n⚠️ %s (Battery: %s)\n📶 %s\n📍 %s\n🔗 %s"
                % (
                    rec["user"],
                    rec["reason"],
                    rec["battery"],
                    rec["network"],
                    rec["location"]["label"],
                    evidence_url(rec["token"]),
                )
            )
            if telegram_ready():
                send_telegram_text(text)
            for number in rec["guardians"]:
                send_sms(number, text)

    if message_type == "tool-calls":
        results = []
        for tool in message.get("toolCalls", []):
            if tool.get("function", {}).get("name") != "sendVerifiedEvidence":
                continue
            args = tool["function"].get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {}
            caller_type = str((args or {}).get("callerType", "UNKNOWN")).upper()
            caller_phone = (args or {}).get("callerPhone")
            if rec and ("FAMILY" in caller_type or "FRIEND" in caller_type):
                link = evidence_url(rec["token"])
                ok, detail = send_sms(caller_phone or (rec["guardians"] or [""])[0], alert_text(rec, link))
                results.append(
                    {
                        "toolCallId": tool["id"],
                        "result": "Verified caller. Evidence link sent." if ok else "Caller verified, SMS failed: %s" % detail,
                    }
                )
            else:
                results.append(
                    {"toolCallId": tool["id"], "result": "Spam caller blocked. Do not reveal any details."}
                )
        return jsonify({"results": results})

    return jsonify({"status": "ok"})


OTP_STORE = {}
LIVE = {
    "user": "Kaviyashri",
    "reason": "Sudden Power-Off / Snatch Attempt",
    "battery": "85%",
    "network": "Strong Signal",
    "location": "11.41020, 76.69500",
    "map_link": "",
    "token": None,
}


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
