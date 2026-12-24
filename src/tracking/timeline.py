"""Append-only event timeline for the single-user local workbench.

An event records something that happened once; it is never updated or deleted.
Status changes are one kind of event, exposed through the status_history view so
that there is a single source of truth. Times are UTC ISO 8601 strings; the
existing items.stamp column keeps its local-time meaning for UI ordering.
"""
import json
from datetime import datetime, timedelta, timezone

SCHEMA_VERSION = "1"
KINDS = ("status", "migration", "watch", "mail", "calendar", "manual")  # mail is available since requirement 2
SOURCES = ("system", "user", "migration", "mail", "watch")
SOURCE_LABELS = {"system": "系统", "user": "人工登记", "migration": "迁移基线",
                 "mail": "邮件", "watch": "回查"}


def source_label(source):
    return SOURCE_LABELS.get(source, source)


def display_time(value, utc_offset="+08:00"):
    """Events are stored in UTC; render in the candidate's own UTC offset."""
    from src.tracking.eligibility import offset_hours  # local import avoids a module cycle
    try:
        moment = datetime.fromisoformat(str(value)).astimezone(
            timezone(timedelta(hours=offset_hours(utc_offset))))
        return moment.strftime("%Y-%m-%d %H:%M") + f" (UTC{utc_offset})"
    except (TypeError, ValueError):
        return str(value or "")


def utcnow():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def json_text(value):
    return json.dumps(value or {}, ensure_ascii=False, sort_keys=True)


def create_tables(db):
    db.execute("""CREATE TABLE IF NOT EXISTS events(
                   id INTEGER PRIMARY KEY, kind TEXT NOT NULL, code TEXT,
                   dedupe_key TEXT UNIQUE, occurred_at TEXT, recorded_at TEXT NOT NULL,
                   source TEXT NOT NULL, confidence REAL DEFAULT 1.0,
                   needs_review INTEGER DEFAULT 0, summary TEXT NOT NULL,
                   payload TEXT NOT NULL DEFAULT '{}')""")
    db.execute("CREATE INDEX IF NOT EXISTS events_code_time ON events(code,recorded_at)")
    db.execute("CREATE INDEX IF NOT EXISTS events_kind_time ON events(kind,recorded_at)")
    db.execute("CREATE INDEX IF NOT EXISTS events_recorded ON events(recorded_at)")
    db.execute("""CREATE VIEW IF NOT EXISTS status_history AS
                  SELECT id, code, recorded_at, source,
                         json_extract(payload,'$.from') AS from_status,
                         json_extract(payload,'$.to') AS to_status, summary
                  FROM events WHERE kind='status'""")


def migrate(db):
    """Create the timeline and seed one honest baseline per pre-existing item.

    Past transitions cannot be reconstructed, so no intermediate steps are
    invented. INSERT OR IGNORE with a stable dedupe key makes repeated starts
    and upgrades idempotent.
    """
    create_tables(db)
    recorded = utcnow()
    db.execute("""INSERT OR IGNORE INTO events
                  (kind,code,dedupe_key,occurred_at,recorded_at,source,confidence,needs_review,summary,payload)
                  SELECT 'migration',code,'migration:'||code,NULL,?,'migration',1.0,0,
                         '启用时间轴前的状态快照',json_object('status',status,'stamp',stamp)
                  FROM items""", (recorded,))
    db.execute("INSERT OR REPLACE INTO preferences(key,value) VALUES('schema_version',?)",
               (SCHEMA_VERSION,))


def record_event(db, kind, summary, *, code=None, source="system", payload=None,
                  dedupe_key=None, occurred_at=None, confidence=1.0, needs_review=False):
    """Insert one event inside the caller's transaction. Return 1, or 0 if deduplicated."""
    if kind not in KINDS or source not in SOURCES:
        raise ValueError("未知的事件类型或来源")
    changed = db.execute("""INSERT OR IGNORE INTO events
        (kind,code,dedupe_key,occurred_at,recorded_at,source,confidence,needs_review,summary,payload)
        VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (kind, code, dedupe_key, occurred_at, utcnow(), source, confidence,
         int(bool(needs_review)), summary, json_text(payload)))
    return changed.rowcount


def record_transition(db, code, from_status, to_status, *, source="system", reason="",
                      dedupe_key=None):
    """Record a real status change; equal values and unknown rows produce nothing."""
    if from_status is None or from_status == to_status:
        return 0
    return record_event(db, "status", summary=f"{from_status or '—'} → {to_status}",
                        code=code, source=source, dedupe_key=dedupe_key,
                        payload={"from": from_status or "", "to": to_status, "reason": reason})


def query_events(db, *, code=None, kind=None, limit=50, before_id=None, utc_offset="+08:00"):
    """Newest-first, cursor-paginated read. The id cursor stays stable on inserts."""
    where, params = [], []
    if code is not None:
        where.append("code=?")
        params.append(code)
    if kind is not None:
        where.append("kind=?")
        params.append(kind)
    if before_id is not None:
        where.append("id<?")
        params.append(before_id)
    sql = "SELECT * FROM events" + (" WHERE " + " AND ".join(where) if where else "")
    rows = db.execute(sql + " ORDER BY id DESC LIMIT ?", [*params, max(1, min(int(limit), 200))]).fetchall()
    result = []
    for row in rows:
        item = {key: row[key] for key in row.keys()}
        item["payload"] = json.loads(item["payload"] or "{}")
        item["needs_review"] = bool(item["needs_review"])
        item["display_time"] = display_time(item["recorded_at"], utc_offset)
        item["source_label"] = source_label(item["source"])
        result.append(item)
    return result
