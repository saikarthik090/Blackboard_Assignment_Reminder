# 📚 Blackboard Assignment Reminder Bot (Telegram / WhatsApp)

[![Tests](https://github.com/saikarthik090/Blackboard_Assignment_Reminder/actions/workflows/tests.yml/badge.svg)](https://github.com/saikarthik090/Blackboard_Assignment_Reminder/actions/workflows/tests.yml)

A serverless bot that watches my **Blackboard** course calendar and sends reminders to my phone on **Telegram** or **WhatsApp** (Meta Cloud API) so I never miss a deadline.
It runs every hour on **GitHub Actions**, so there's no server to host and it costs nothing.

> **Why I built it:** I once missed an assignment submission because the deadline slipped my mind between classes and work shifts. Checking Blackboard by hand wasn't reliable, so I automated it to message me on the apps I already check all day.

---

## ✨ Features

| Message | When |
|---|---|
| 🆕 **New assignment alert** | A new assignment, quiz or test appears on Blackboard |
| 📅 **Reschedule alert** | An instructor changes a due date |
| ⏰ **Countdown reminders** | 3 days, 1 day, 6 hours and 2 hours before each deadline |
| ☀️ **Morning digest** | Every day at 8 AM, a list of everything due in the next 7 days |

- **No password sharing.** It uses Blackboard's read-only calendar feed (iCal), not my login.
- **No duplicate spam.** It keeps a small state file so each reminder is sent once. If a new item shows up with only 5 hours left, it sends only the most urgent reminder.
- **Timezone-aware.** Times are converted from UTC to America/Toronto, and all-day items are treated as due at 11:59 PM.
- **Unit-tested.** The decision logic is a pure function covered by pytest, which runs in CI on every push.

## 🏗️ Architecture

```mermaid
flowchart LR
    A[GitHub Actions<br/>hourly cron] --> B[reminder.py]
    B -->|HTTPS GET| C[(Blackboard<br/>iCal feed)]
    B <-->|read / commit| D[(state.json)]
    B -->|plan_messages| E{New? Changed?<br/>Due soon? 8 AM?}
    E -->|messages| F{Channel}
    F --> T[Telegram Bot API] --> P[📱 Phone]
    F --> W[Meta WhatsApp<br/>Cloud API] --> P
```

1. **Fetch:** download the `.ics` calendar feed from Blackboard.
2. **Parse:** `icalendar` turns it into items with a title, due date and unique ID.
3. **Decide:** `plan_messages()` compares the items with the saved state and works out which alerts to send.
4. **Notify:** send each message on the first configured channel: Telegram Bot API, then the Meta WhatsApp Cloud API (approved template messages), then CallMeBot. Adding a channel means writing one small send function.
5. **Persist:** commit the updated `state.json` back to the repo so the next run remembers what was already sent.

## 🛠️ Tech Stack
Python 3.12 · icalendar · requests · Telegram Bot API · Meta WhatsApp Cloud API (Graph API, message templates) · GitHub Actions (cron + CI) · pytest

## 🚀 Setup

1. **Calendar feed:** in Blackboard, go to Calendar → ⚙️ → *Get calendar feed* and copy the link. Save it as the secret `BB_ICS_URL` (*Settings → Secrets and variables → Actions*).
2. Pick **one** channel:

### Option A: Telegram (quickest)
1. In Telegram, message **@BotFather**, send `/newbot`, and follow the prompts. Copy the **bot token**.
2. Open your new bot and press **Start**.
3. Visit `https://api.telegram.org/bot<TOKEN>/getUpdates` and copy the number after `"chat":{"id":`.
4. Add the secrets `TG_TOKEN` and `TG_CHAT_ID`.

### Option B: WhatsApp (Meta Cloud API)
1. At [developers.facebook.com](https://developers.facebook.com), create an app with the WhatsApp product. On *WhatsApp → API Setup*, copy the **Phone number ID** of the free test number and add your own number as a verified recipient.
2. In Meta Business Settings, go to *System users* → add an admin system user → assign the app → generate a token (no expiry) with `whatsapp_business_messaging` and `whatsapp_business_management`.
3. In WhatsApp Manager, create a **Utility** template named `assignment_alert` whose body has one variable, e.g. `Blackboard update: {{1}}`.
4. Add the secrets `WA_TOKEN`, `WA_PHONE_ID` and `WA_TO`.

3. **Test:** go to *Actions → Assignment reminders → Run workflow* and tick **test**.

> WhatsApp template variables can't contain line breaks, so multi-line alerts are flattened into one line (`line 1 | line 2`) before sending.

### Run locally
```bash
pip install -r requirements.txt
export BB_ICS_URL="..." DRY_RUN=1   # DRY_RUN prints messages instead of sending
python reminder.py
pytest -q
```

## 🔮 Future Improvements
- Use an LLM to summarize long course announcements into a single WhatsApp line
- Priority scoring based on assignment weight and how much time is left
- Two-way commands (e.g. reply "done" to stop reminders for an item)
- Support for other LMSs (Canvas, Moodle, D2L), which also export iCal

## 📄 License
MIT
