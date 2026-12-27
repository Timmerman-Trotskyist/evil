import os
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
import requests
from google import genai
from google.genai.errors import APIError
from supabase import create_client

# --- Config ---
MODELS = [
    "gemini-3.5-flash-lite",
    "gemma-4-26b-a4b-it",  # Double-check exact model ID in AI Studio
]
DISCORD_WEBHOOK_URL = os.environ["DISCORD_WEBHOOK_URL"]
APPROVAL_URL = "https://timmerman-trotskyist.github.io/evil/"

HIGH_COUNT_THRESHOLD = 10
MAX_AGE_HOURS = 6
COOLDOWN_HOURS = 1
LOCAL_TZ = ZoneInfo("America/Denver")  # Utah time
ACTIVE_START_HOUR = 9   # 9:00 AM
ACTIVE_END_HOUR = 21    # 9:00 PM

ai_client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
db = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_KEY"])


def generate_draft(sender: str, channel: str, message: str) -> str:
    prompt = (
        "You draft short, polite customer replies for a local business.\n\n"
        f"Channel: {channel}\nFrom: {sender}\nMessage: {message}\n\n"
        "Write the drafted reply:"
    )
    for model_name in MODELS:
        try:
            response = ai_client.models.generate_content(
                model=model_name, contents=prompt
            )
            return f"[{model_name}] {response.text.strip()}"
        except APIError as e:
            if e.code == 429:
                print(f"Hit limit on {model_name}, switching...")
                continue
            raise
    raise RuntimeError("All models hit their rate limit for today.")


def should_send_alert(last_notified_iso: str | None, now_utc: datetime) -> bool:
    local_hour = now_utc.astimezone(LOCAL_TZ).hour
    if not (ACTIVE_START_HOUR <= local_hour < ACTIVE_END_HOUR):
        return False
    if last_notified_iso:
        elapsed = (now_utc - datetime.fromisoformat(last_notified_iso)).total_seconds() / 3600
        if elapsed < COOLDOWN_HOURS:
            return False
    return True


def check_and_notify():
    pending = db.table("drafts").select("created_at").eq("status", "pending").execute().data
    count = len(pending)
    if count == 0:
        return

    state_res = db.table("app_state").select("value").eq("key", "last_notified_at").execute().data
    last_notified = state_res[0]["value"] if state_res else None
    now_utc = datetime.now(timezone.utc)

    if not should_send_alert(last_notified, now_utc):
        return

    oldest_hours = max(
        (now_utc - datetime.fromisoformat(d["created_at"])).total_seconds() / 3600
        for d in pending
    )

    alerts = []
    if count >= HIGH_COUNT_THRESHOLD:
        alerts.append(f"{count} drafts waiting")
    if oldest_hours >= MAX_AGE_HOURS:
        alerts.append(f"oldest is {oldest_hours:.1f}h old")

    if not alerts:
        return

    message = f"Action needed: {', '.join(alerts)}."
    res = requests.post(
        DISCORD_WEBHOOK_URL,
        json={"content": f"**AI Reply Queue Alert**\n{message}\n{APPROVAL_URL}"},
        timeout=10,
    )
    res.raise_for_status()
    db.table("app_state").upsert({"key": "last_notified_at", "value": now_utc.isoformat()}).execute()


if __name__ == "__main__":
    # Plug in your incoming message source (e.g., Gmail IMAP) here:
    # For each new message, call generate_draft() and insert into db.table("drafts")
    check_and_notify()
    print("Run complete.")
