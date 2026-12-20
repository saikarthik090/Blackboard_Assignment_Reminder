import datetime as dt
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from reminder import TZ, new_state, parse_ics, plan_messages  # noqa: E402

NOW = dt.datetime(2026, 11, 27, 9, 0, tzinfo=TZ)


def item(uid, title, hours):
    return {"uid": uid, "title": title, "due": NOW + dt.timedelta(hours=hours)}


def initialized(items):
    _, state = plan_messages(items, new_state(), NOW)
    return state


def test_first_run_sends_welcome_and_learns_items():
    msgs, state = plan_messages([item("a", "Essay", 100)], new_state(), NOW)
    assert "tracker is live" in msgs[0]
    assert "a" in state["known"]


def test_second_run_is_silent():
    items = [item("a", "Essay", 100)]
    msgs, _ = plan_messages(items, initialized(items), NOW)
    assert msgs == []


def test_new_assignment_is_announced():
    state = initialized([item("a", "Essay", 100)])
    msgs, _ = plan_messages([item("a", "Essay", 100), item("b", "Quiz", 200)], state, NOW)
    assert any("New on Blackboard" in m and "Quiz" in m for m in msgs)


def test_only_most_urgent_reminder_sent():
    state = initialized([])
    msgs, state = plan_messages([item("a", "Lab", 5)], state, NOW)
    reminders = [m for m in msgs if "Due in" in m or "TOMORROW" in m or "days left" in m]
    assert len(reminders) == 1 and "6 hours" in reminders[0]
    # later run at the same time: no repeat
    msgs, _ = plan_messages([item("a", "Lab", 5)], state, NOW)
    assert msgs == []


def test_due_date_change_detected():
    state = initialized([item("a", "Essay", 100)])
    msgs, _ = plan_messages([item("a", "Essay", 150)], state, NOW)
    assert any("Due date changed" in m for m in msgs)


def test_morning_digest_once_per_day():
    items = [item("a", "Essay", 30)]
    state = initialized(items)
    state["last_digest"] = None
    msgs, state = plan_messages(items, state, NOW, name="Sai")
    assert any("Good morning Sai" in m for m in msgs)
    msgs, _ = plan_messages(items, state, NOW + dt.timedelta(hours=1))
    assert not any("Good morning" in m for m in msgs)


def test_parse_ics_handles_utc_and_all_day():
    raw = (b"BEGIN:VCALENDAR\nVERSION:2.0\n"
           b"BEGIN:VEVENT\nUID:x\nSUMMARY:A1 Due\nDTSTART:20261201T045900Z\nEND:VEVENT\n"
           b"BEGIN:VEVENT\nUID:y\nSUMMARY:Exam\nDTSTART;VALUE=DATE:20261210\nEND:VEVENT\n"
           b"END:VCALENDAR\n")
    items = {i["uid"]: i for i in parse_ics(raw)}
    assert items["x"]["due"].hour == 23 and items["x"]["due"].day == 30  # UTC -> Toronto
    assert items["y"]["due"].hour == 23 and items["y"]["due"].minute == 59


def test_template_param_is_single_line_and_short():
    from reminder import to_template_param
    p = to_template_param("☀️ Good morning!\n• A1 — Mon\n\n•   Quiz    — Tue\t\n" + "x" * 2000)
    assert "\n" not in p and "\t" not in p and "    " not in p
    assert p.startswith("☀️ Good morning! | • A1 — Mon | • Quiz — Tue")
    assert len(p) <= 900


def test_cloud_payload_shapes():
    from reminder import build_cloud_payload
    test = build_cloud_payload("+16475550000", None, "assignment_alert", "en")
    assert test["to"] == "16475550000"
    assert test["template"]["name"] == "hello_world"
    real = build_cloud_payload("+16475550000", "⚠️ Due TOMORROW\nEssay", "assignment_alert", "en")
    param = real["template"]["components"][0]["parameters"][0]["text"]
    assert real["template"]["name"] == "assignment_alert"
    assert param == "⚠️ Due TOMORROW | Essay"


def test_channel_priority(monkeypatch):
    from reminder import active_channel
    for k in ("TG_TOKEN", "TG_CHAT_ID", "WA_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    assert active_channel() == "whatsapp-callmebot"
    monkeypatch.setenv("WA_TOKEN", "x")
    assert active_channel() == "whatsapp-cloud"
    monkeypatch.setenv("TG_TOKEN", "t")
    monkeypatch.setenv("TG_CHAT_ID", "1")
    assert active_channel() == "telegram"
