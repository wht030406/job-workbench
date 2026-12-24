"""Interview-time parsing, human confirmation and RFC 5545 calendar export.

All events are stored in UTC; the original wording and the candidate's UTC
offset are kept so a cross-timezone interview can always be re-checked.
"""
import json
import re
from datetime import date, datetime, timedelta, timezone

from src.tracking.eligibility import offset_hours
from src.tracking.timeline import record_event, utcnow

DATE = re.compile(r"(20\d{2})[-/年](\d{1,2})[-/月](\d{1,2})|(\d{1,2})月(\d{1,2})日")
TIME = re.compile(r"(上午|下午|晚上)?\s*(\d{1,2})[:：时](\d{2})?分?")
SAFE = re.compile(r"[,;\\\n]")


def escape(value):
    return SAFE.sub(lambda m: "\\" + ("n" if m.group(0) == "\n" else m.group(0)), str(value))


def extract_datetime(text, utc_offset="+08:00", today=None):
    """Return (utc_iso, precision, matched_text). Never guesses a missing date."""
    text = str(text or "")
    base = today or datetime.now(timezone.utc).date()
    found_date = DATE.search(text)
    if not found_date:
        return None, "none", ""
    if found_date.group(1):
        year, month, day = int(found_date.group(1)), int(found_date.group(2)), int(found_date.group(3))
    else:
        year, month, day = base.year, int(found_date.group(4)), int(found_date.group(5))
    try:
        day_value = date(year, month, day)
    except ValueError:
        return None, "none", found_date.group(0)
    found_time = TIME.search(text[found_date.end():]) or TIME.search(text)
    hour, minute = 9, 0
    precision = "date"
    if found_time:
        hour = int(found_time.group(2))
        minute = int(found_time.group(3) or 0)
        period = found_time.group(1) or ""
        if period in ("下午", "晚上") and hour < 12:
            hour += 12
        if period == "上午" and hour == 12:
            hour = 0
        if hour > 23 or minute > 59:
            return None, "none", found_date.group(0)
        precision = "minute"
    local = datetime(day_value.year, day_value.month, day_value.day, hour, minute,
                     tzinfo=timezone(timedelta(hours=offset_hours(utc_offset))))
    return (local.astimezone(timezone.utc).isoformat(timespec="seconds"), precision,
            (found_date.group(0) + (" " + found_time.group(0) if found_time else "")).strip())


def _payload(row):
    value = row["payload"] if isinstance(row["payload"], dict) else json.loads(row["payload"] or "{}")
    return value


def candidates(db, limit=100):
    rows = db.execute("SELECT * FROM events WHERE kind='mail' AND needs_review=1 ORDER BY id DESC LIMIT ?",
                      (max(1, min(int(limit), 200)),)).fetchall()
    return [{**{key: r[key] for key in r.keys()}, "payload": _payload(r)} for r in rows]


def confirmed(db, limit=100):
    rows = db.execute("""SELECT * FROM events WHERE kind='mail' AND needs_review=0
                         ORDER BY id DESC LIMIT ?""", (max(1, min(int(limit), 200)),)).fetchall()
    result = []
    for r in rows:
        item = {**{key: r[key] for key in r.keys()}, "payload": _payload(r)}
        if item["payload"].get("confirmed"):
            result.append(item)
    return result


def confirm(db, event_id, code="", utc_offset="+08:00", when_text=None):
    """Human confirmation only: no items.status write, no automatic inference."""
    row = db.execute("SELECT * FROM events WHERE id=? AND kind='mail' AND needs_review=1", (event_id,)).fetchone()
    if not row:
        raise ValueError("候选事件不存在或已处理")
    payload = _payload(row)
    if code:
        if not db.execute("SELECT 1 FROM items WHERE code=?", (code,)).fetchone():
            raise ValueError("岗位编号不在本机投递列表中")
        payload["code"] = code
    start, precision, matched = extract_datetime(when_text if when_text is not None else payload.get("when_text", ""),
                                                utc_offset)
    payload.update(confirmed=True, confirmed_at=utcnow(), start_at=start, precision=precision,
                   when_matched=matched, tz=utc_offset)
    db.execute("UPDATE events SET needs_review=0,occurred_at=?,payload=? WHERE id=?",
               (start, json.dumps(payload, ensure_ascii=False, sort_keys=True), event_id))
    record_event(db, "calendar", "已确认并加入日历 · " + payload.get("kind", "事件"),
                 code=payload.get("code") or None, source="user",
                 dedupe_key="calendar:" + str(event_id),
                 payload={"event_id": event_id, "start_at": start, "precision": precision})
    return payload


def reject(db, event_id):
    row = db.execute("SELECT * FROM events WHERE id=? AND kind='mail' AND needs_review=1", (event_id,)).fetchone()
    if not row:
        raise ValueError("候选事件不存在或已处理")
    payload = _payload(row)
    payload.update(rejected=True, confirmed=False)
    db.execute("UPDATE events SET needs_review=0,payload=? WHERE id=?",
               (json.dumps(payload, ensure_ascii=False, sort_keys=True), event_id))
    return True


def vevent(item):
    """VEVENT lines for a confirmed mail event; UID derives from the dedupe key."""
    payload = item["payload"]
    start = datetime.fromisoformat(payload["start_at"]).astimezone(timezone.utc)
    all_day = payload.get("precision") == "date"
    start_line = ("DTSTART;VALUE=DATE:" + start.strftime("%Y%m%d")) if all_day else \
                 ("DTSTART:" + start.strftime("%Y%m%dT%H%M%SZ"))
    end = start + timedelta(days=1) if all_day else start + timedelta(hours=1)
    end_line = ("DTEND;VALUE=DATE:" + end.strftime("%Y%m%d")) if all_day else \
               ("DTEND:" + end.strftime("%Y%m%dT%H%M%SZ"))
    description = "原文时间：" + str(payload.get("when_matched") or payload.get("when_text") or "未标明") + \
                  " (UTC" + str(payload.get("tz") or "+08:00") + ")" + \
                  "\\n来源：招聘邮件 · " + str(payload.get("subject") or "") + \
                  "\\n原文片段：" + escape(payload.get("quote") or "")[:200] + \
                  "\\n以邮件原文为准，本机仅做辅助整理。"
    return ["BEGIN:VEVENT", "UID:" + item["dedupe_key"] + "@job-workbench.local",
            "DTSTAMP:" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"), start_line, end_line,
            "SUMMARY:" + escape(payload.get("kind", "事件") + " · " +
                                (payload.get("code") or payload.get("subject") or "待核对")[:80]),
            "DESCRIPTION:" + description,
            "BEGIN:VALARM", "TRIGGER:" + ("-P1D" if all_day else "-PT60M"),
            "ACTION:DISPLAY", "DESCRIPTION:" + escape(payload.get("kind", "事件") + "提醒"),
            "END:VALARM", "END:VEVENT"]


def wrap(blocks):
    return "\r\n".join(["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Job Workbench//Calendar//ZH",
                        "CALSCALE:GREGORIAN", *blocks, "END:VCALENDAR"]) + "\r\n"


def event_ics(item):
    return wrap(vevent(item))


def feed(db):
    """Local subscription file: confirmed interview events + deadline reminders."""
    from src.tracking import reminders
    blocks = []
    for item in confirmed(db):
        if item["payload"].get("start_at"):
            blocks.extend(vevent(item))
    for reminder in db.execute("SELECT * FROM reminders WHERE dismissed=0").fetchall():
        blocks.extend(reminders.vevent(dict(reminder)))
    return wrap(blocks)
