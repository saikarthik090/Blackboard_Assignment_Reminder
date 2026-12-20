"""
Blackboard -> WhatsApp assignment reminder bot.

Reads a private Blackboard calendar feed (.ics) and sends WhatsApp messages
to Telegram or WhatsApp (Meta Cloud API / CallMeBot) when:
  * a NEW assignment / test appears
  * a due date CHANGES
  * something is due in 3 days, 1 day, 6 hours or 2 hours
  * every morning (digest of everything due in the next 7 days)

Environment variables (stored as GitHub Actions secrets):
  BB_ICS_URL   - Blackboard calendar feed link
  Telegram (used first when set):
    TG_TOKEN     - bot token from @BotFather
    TG_CHAT_ID   - your chat id
  Meta WhatsApp Cloud API (recommended):
    WA_TOKEN     - permanent system-user access token
    WA_PHONE_ID  - "Phone number ID" from the WhatsApp API Setup page
    WA_TO        - your WhatsApp number with country code, e.g. +14165551234
    WA_TEMPLATE  - approved template name (default: assignment_alert)
  CallMeBot (fallback, used when WA_TOKEN is not set):
    WA_PHONE     - your WhatsApp number with country code
    WA_APIKEY    - CallMeBot API key
Optional:
  USER_NAME   - name used in the morning greeting
  DRY_RUN=1   - print messages instead of sending them

Usage:
  python reminder.py          # normal run (scheduled hourly)
  python reminder.py --test   # send one test message (hello_world template)
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
import time
import urllib.parse
from zoneinfo import ZoneInfo

import requests
from icalendar import Calendar

TZ = ZoneInfo("America/Toronto")
STATE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state.json")
DIGEST_HOUR = 8   # morning digest time (local)
DIGEST_DAYS = 7   # how far ahead the digest looks
FORGET_AFTER_DAYS = 3
THRESHOLDS = [    # (hours before due, label) - largest first
    (72, "⏰ 3 days left"),
    (24, "⚠️ Due TOMORROW"),
    (6, "🚨 Due in 6 hours"),
    (2, "🔥 Due in 2 HOURS - submit now!"),
]


# ------------------------------------------------------------------ calendar
def to_local(value) -> dt.datetime:
    """Convert an iCal date/datetime into an aware Toronto datetime."""
    if isinstance(value, dt.datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=dt.timezone.utc)
        return value.astimezone(TZ)
    # all-day item -> treat as due at 11:59 PM that day
    return dt.datetime.combine(value, dt.time(23, 59), tzinfo=TZ)


def parse_ics(raw: bytes) -> list[dict]:
    """Turn raw .ics bytes into a list of {uid, title, due} items."""
    items = []
    for ev in Calendar.from_ical(raw).walk("VEVENT"):
        when = ev.get("DTEND") or ev.get("DTSTART")
        if when is None:
            continue
        due = to_local(when.dt)
        title = str(ev.get("SUMMARY", "Untitled")).strip()
        uid = str(ev.get("UID") or f"{title}|{due.isoformat()}")
        items.append({"uid": uid, "title": title, "due": due})
    return items


def fetch_items(url: str) -> list[dict]:
    r = requests.get(url, timeout=60)
    r.raise_for_status()
    return parse_ics(r.content)


def fmt_due(due: dt.datetime) -> str:
    return due.strftime("%a %b %d, %I:%M %p").replace(" 0", " ")


# ------------------------------------------------------------------ state
def new_state() -> dict:
    return {"known": {}, "sent": [], "last_digest": None, "initialized": False}


def load_state(path: str = STATE_FILE) -> dict:
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    return new_state()


def save_state(state: dict, path: str = STATE_FILE) -> None:
    with open(path, "w") as f:
        json.dump(state, f, indent=2, sort_keys=True)


# ------------------------------------------------------------------ core logic
def plan_messages(items: list[dict], state: dict, now: dt.datetime,
                  name: str = "") -> tuple[list[str], dict]:
    """Pure function: decide which messages to send and return the new state.

    Kept free of network calls so it can be unit-tested.
    """
    state = json.loads(json.dumps(state))  # deep copy
    messages: list[str] = []
    hello = f" {name}" if name else ""
    upcoming = sorted((i for i in items if i["due"] > now), key=lambda i: i["due"])
    sent = set(state["sent"])

    # 1. first run: learn existing items silently, send one welcome summary
    if not state["initialized"]:
        for i in items:
            state["known"][i["uid"]] = i["due"].isoformat()
        lines = [f"✅ Assignment tracker is live! {len(upcoming)} upcoming item(s):"]
        lines += [f"• {i['title']} — {fmt_due(i['due'])}" for i in upcoming[:10]]
        messages.append("\n".join(lines))
        state["initialized"] = True

    # 2. new or rescheduled items
    for i in upcoming:
        old = state["known"].get(i["uid"])
        if old is None:
            messages.append(f"🆕 New on Blackboard:\n{i['title']}\nDue: {fmt_due(i['due'])}")
        elif old != i["due"].isoformat():
            messages.append(f"📅 Due date changed:\n{i['title']}\nNow due: {fmt_due(i['due'])}")
            sent = {k for k in sent if not k.startswith(i["uid"] + "|")}
        state["known"][i["uid"]] = i["due"].isoformat()

    # 3. countdown reminders - only the most urgent threshold reached
    for i in upcoming:
        hours_left = (i["due"] - now).total_seconds() / 3600
        reached = [(h, label) for h, label in THRESHOLDS if hours_left <= h]
        if not reached:
            continue
        h, label = reached[-1]
        if f"{i['uid']}|{h}" not in sent:
            messages.append(f"{label}\n📝 {i['title']}\nDue: {fmt_due(i['due'])}")
            sent.update(f"{i['uid']}|{hh}" for hh, _ in reached)

    # 4. morning digest
    today = now.date().isoformat()
    if now.hour >= DIGEST_HOUR and state["last_digest"] != today:
        soon = [i for i in upcoming if i["due"] <= now + dt.timedelta(days=DIGEST_DAYS)]
        if soon:
            lines = [f"☀️ Good morning{hello}! Due in the next {DIGEST_DAYS} days:"]
            lines += [f"• {i['title']} — {fmt_due(i['due'])}" for i in soon]
        else:
            lines = [f"☀️ Good morning{hello}! Nothing due in the next {DIGEST_DAYS} days 🎉"]
        messages.append("\n".join(lines))
        state["last_digest"] = today

    # 5. forget items that finished a while ago
    cutoff = now - dt.timedelta(days=FORGET_AFTER_DAYS)
    gone = {u for u, d in state["known"].items() if dt.datetime.fromisoformat(d) < cutoff}
    for u in gone:
        del state["known"][u]
    state["sent"] = sorted(k for k in sent if k.split("|")[0] not in gone)
    return messages, state


# ------------------------------------------------------------------ WhatsApp
GRAPH_URL = "https://graph.facebook.com/{version}/{phone_id}/messages"
MAX_PARAM_CHARS = 900


def to_template_param(text: str) -> str:
    """WhatsApp template variables can't contain newlines, tabs or long runs
    of spaces, so flatten a multi-line message into one line."""
    lines = [" ".join(line.split()) for line in text.splitlines()]
    flat = " | ".join(line for line in lines if line)
    if len(flat) > MAX_PARAM_CHARS:
        flat = flat[: MAX_PARAM_CHARS - 1] + "…"
    return flat


def build_cloud_payload(to: str, text: str | None, template: str, lang: str) -> dict:
    """Request body for the Meta WhatsApp Cloud API.
    text=None sends Meta's pre-approved hello_world template (setup test)."""
    if text is None:
        tpl = {"name": "hello_world", "language": {"code": "en_US"}}
    else:
        tpl = {
            "name": template,
            "language": {"code": lang},
            "components": [{
                "type": "body",
                "parameters": [{"type": "text", "text": to_template_param(text)}],
            }],
        }
    return {"messaging_product": "whatsapp", "to": to.lstrip("+"),
            "type": "template", "template": tpl}


def send_cloud_api(text: str | None) -> bool:
    url = GRAPH_URL.format(version=os.environ.get("GRAPH_VERSION", "v23.0"),
                           phone_id=os.environ["WA_PHONE_ID"])
    payload = build_cloud_payload(
        os.environ["WA_TO"], text,
        os.environ.get("WA_TEMPLATE", "assignment_alert"),
        os.environ.get("WA_TEMPLATE_LANG", "en"),
    )
    r = requests.post(url, json=payload, timeout=30,
                      headers={"Authorization": f"Bearer {os.environ['WA_TOKEN']}"})
    if r.status_code != 200:
        print(f"WhatsApp Cloud API send failed ({r.status_code}): {r.text[:300]}")
        return False
    return True


def send_callmebot(text: str) -> bool:
    url = (
        "https://api.callmebot.com/whatsapp.php?"
        f"phone={urllib.parse.quote(os.environ['WA_PHONE'])}"
        f"&text={urllib.parse.quote(text)}"
        f"&apikey={urllib.parse.quote(os.environ['WA_APIKEY'])}"
    )
    r = requests.get(url, timeout=30)
    time.sleep(3)  # respect CallMeBot rate limit
    if r.status_code != 200:
        print(f"CallMeBot send failed ({r.status_code}): {r.text[:200]}")
        return False
    return True


# ------------------------------------------------------------------ Telegram
TEST_TEXT = "👋 Test from your Blackboard assignment tracker. Notifications are working!"


def send_telegram(text: str | None) -> bool:
    url = f"https://api.telegram.org/bot{os.environ['TG_TOKEN']}/sendMessage"
    r = requests.post(url, timeout=30, json={
        "chat_id": os.environ["TG_CHAT_ID"],
        "text": (text or TEST_TEXT)[:4000],
        "disable_web_page_preview": True,
    })
    if r.status_code != 200:
        print(f"Telegram send failed ({r.status_code}): {r.text[:300]}")
        return False
    return True


# ------------------------------------------------------------------ dispatcher
def active_channel() -> str:
    """Pick the first channel whose secrets are configured."""
    if os.environ.get("TG_TOKEN") and os.environ.get("TG_CHAT_ID"):
        return "telegram"
    if os.environ.get("WA_TOKEN"):
        return "whatsapp-cloud"
    return "whatsapp-callmebot"


def send_whatsapp(text: str | None) -> bool:
    """Send a notification on the configured channel:
    Telegram > Meta WhatsApp Cloud API > CallMeBot.
    text=None means 'setup test message'."""
    if os.environ.get("DRY_RUN") == "1":
        print("---- WOULD SEND ----\n" + (text or "[test message]") + "\n")
        return True
    channel = active_channel()
    if channel == "telegram":
        return send_telegram(text)
    if channel == "whatsapp-cloud":
        return send_cloud_api(text)
    return send_callmebot(text or TEST_TEXT)


# ------------------------------------------------------------------ entry point
def main() -> None:
    if "--test" in sys.argv:
        sys.exit(0 if send_whatsapp(None) else 1)
    items = fetch_items(os.environ["BB_ICS_URL"])
    messages, state = plan_messages(items, load_state(), dt.datetime.now(TZ),
                                    os.environ.get("USER_NAME", ""))
    failed = sum(not send_whatsapp(m) for m in messages)
    save_state(state)
    print(f"Checked {len(items)} calendar items, sent {len(messages) - failed}/{len(messages)} message(s).")
    if failed:
        sys.exit(1)  # makes the GitHub Actions run show red so you notice


if __name__ == "__main__":
    main()
