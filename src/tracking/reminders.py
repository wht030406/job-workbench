"""Campus-recruitment deadline reminders, generated entirely from local data."""
import json
import re
from datetime import date, datetime, timedelta, timezone

from src.tracking import timeline
from src.tracking.eligibility import offset_hours

LADDER = (30, 14, 7, 3, 1, 0)
TRACKING = ("已提交", "邮件已发送", "待核实", "投递中")
ICAL_SAFE = re.compile(r"[,;\\\n]")


def create_tables(db):
    db.execute("""CREATE TABLE IF NOT EXISTS job_deadlines(
                   code TEXT PRIMARY KEY, deadline_at TEXT DEFAULT '',
                   precision TEXT DEFAULT 'date', tz TEXT DEFAULT '',
                   source TEXT DEFAULT '', confidence REAL DEFAULT 1.0,
                   observed_at TEXT DEFAULT '', note TEXT DEFAULT '')""")
    db.execute("""CREATE TABLE IF NOT EXISTS reminders(
                   id INTEGER PRIMARY KEY, dedupe_key TEXT UNIQUE, code TEXT NOT NULL,
                   kind TEXT NOT NULL, level INTEGER NOT NULL, due_at TEXT NOT NULL,
                   title TEXT NOT NULL, payload TEXT NOT NULL DEFAULT '{}',
                   created_at TEXT NOT NULL, dismissed INTEGER DEFAULT 0)""")
    db.execute("CREATE INDEX IF NOT EXISTS reminders_due ON reminders(dismissed,due_at)")


def parse_deadline(raw, utc_offset):
    """A date-only deadline is midnight in the candidate's own timezone."""
    try:
        day = date.fromisoformat(str(raw).strip())
    except (TypeError, ValueError):
        return None
    local_midnight = datetime(day.year, day.month, day.day,
                              tzinfo=timezone(timedelta(hours=offset_hours(utc_offset))))
    return local_midnight.astimezone(timezone.utc).isoformat(timespec="seconds")


def sync_deadlines(db, catalogue, utc_offset):
    """Mirror catalogue deadlines, recording any change as an event."""
    changed = 0
    now = timeline.utcnow()
    for row in catalogue.execute("SELECT code,deadline FROM jobs WHERE active=1 AND deadline!=''"):
        deadline_at = parse_deadline(row["deadline"], utc_offset)
        if not deadline_at:
            continue
        previous = db.execute("SELECT deadline_at FROM job_deadlines WHERE code=?", (row["code"],)).fetchone()
        db.execute("""INSERT INTO job_deadlines(code,deadline_at,precision,tz,source,confidence,observed_at,note)
                      VALUES(?,?,'date',?,'岗位库',1.0,?,'') ON CONFLICT(code) DO UPDATE SET
                      deadline_at=excluded.deadline_at,tz=excluded.tz,observed_at=excluded.observed_at""",
                   (row["code"], deadline_at, utc_offset, now))
        if previous and previous[0] and previous[0] != deadline_at:
            timeline.record_event(db, "watch", "校招截止日变化", code=row["code"], source="watch",
                                  dedupe_key="deadline-change:" + row["code"] + ":" + deadline_at,
                                  payload={"before": previous[0], "after": deadline_at, "source": "岗位库"})
            changed += 1
    return changed


def generate(db, *, now=None):
    """One reminder per ladder step; already-submitted jobs stop nagging."""
    current = now or datetime.now(timezone.utc)
    added = 0
    for row in db.execute("SELECT * FROM job_deadlines WHERE confidence>=1.0 AND deadline_at!=''").fetchall():
        try:
            deadline = datetime.fromisoformat(row["deadline_at"])
        except ValueError:
            continue
        days_left = (deadline.date() - current.date()).days
        if days_left < 0:
            continue
        submitted = db.execute("SELECT 1 FROM items WHERE code=? AND status IN (" +
                              ",".join("?" for _ in TRACKING) + ")", (row["code"], *TRACKING)).fetchone()
        if submitted:
            continue
        level = next((step for step in sorted(LADDER) if step >= days_left), None)
        if level is None:
            continue
        due = deadline - timedelta(days=level)
        if due > current:
            continue
        key = "deadline:" + row["code"] + ":" + str(level)
        title = ("今天截止" if level == 0 else f"距截止还有 {days_left} 天") + f" · {row['code']}"
        payload = {"level": level, "days_left": days_left, "deadline_at": row["deadline_at"],
                   "source": row["source"], "tz": row["tz"]}
        changed = db.execute("""INSERT OR IGNORE INTO reminders
            (dedupe_key,code,kind,level,due_at,title,payload,created_at) VALUES(?,?,?,?,?,?,?,?)""",
            (key, row["code"], "deadline", level, due.isoformat(timespec="seconds"), title,
             json.dumps(payload, ensure_ascii=False, sort_keys=True), timeline.utcnow()))
        added += changed.rowcount
    return added


def rows(db, limit=50):
    result = []
    for r in db.execute("SELECT * FROM reminders WHERE dismissed=0 ORDER BY due_at DESC LIMIT ?",
                        (max(1, min(int(limit), 200)),)):
        item = {key: r[key] for key in r.keys()}
        item["payload"] = json.loads(item["payload"] or "{}")
        item["dismissed"] = bool(item["dismissed"])
        result.append(item)
    return result


def dismiss(db, dedupe_key):
    return db.execute("UPDATE reminders SET dismissed=1 WHERE dedupe_key=?", (dedupe_key,)).rowcount


def make_handler(state_path, catalogue_path, utc_offset):
    """Phase 0 dispatcher handler: local reads/writes only, no network calls."""
    import sqlite3
    from contextlib import closing

    def deadline(task):
        from pathlib import Path
        catalogue = sqlite3.connect(Path(str(catalogue_path())).as_uri() + "?mode=ro", uri=True)
        catalogue.row_factory = sqlite3.Row
        with closing(sqlite3.connect(str(state_path()), timeout=30)) as db, closing(catalogue):
            db.row_factory = sqlite3.Row
            with db:
                offset = utc_offset() if callable(utc_offset) else utc_offset
                changes = sync_deadlines(db, catalogue, offset)
                added = generate(db)
            return f"changes={changes},reminders={added}"
    return deadline


def vevent(item):
    """All-day VEVENT with a one-day VALARM; UID is the dedupe key (idempotent)."""
    def escape(value):
        return ICAL_SAFE.sub(lambda m: "\\" + ("n" if m.group(0) == "\n" else m.group(0)), str(value))

    day = date.fromisoformat(item["due_at"][:10])
    end_day = (day + timedelta(days=1)).strftime("%Y%m%d")
    return ["BEGIN:VEVENT", "UID:" + item["dedupe_key"] + "@job-workbench.local",
            "DTSTAMP:" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
            "DTSTART;VALUE=DATE:" + day.strftime("%Y%m%d"), "DTEND;VALUE=DATE:" + end_day,
            "SUMMARY:" + escape(item["title"]),
            "DESCRIPTION:" + escape("本机生成的校招截止日提醒，招聘状态以原文为准。"),
            "BEGIN:VALARM", "TRIGGER:-P1D", "ACTION:DISPLAY", "DESCRIPTION:" + escape(item["title"]),
            "END:VALARM", "END:VEVENT"]


def ics(item):
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Job Workbench//Deadline//ZH",
             "CALSCALE:GREGORIAN", *vevent(item), "END:VCALENDAR"]
    return "\r\n".join(lines) + "\r\n"
