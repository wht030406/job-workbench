"""Read-only progress re-checks, adaptive polling and a guarded status machine.

Automatic checks only ever create unconfirmed candidate events. A real status
change requires an explicit human confirmation (or manual entry) and is always
written through timeline.record_transition so the history stays append-only.
"""
import hashlib
import json
import random
import re
from datetime import datetime, timezone

from src.tracking import scheduler
from src.tracking import timeline
from src.application.errors import NeedsInput
from src.application.channels import public_url, verify_identity, page_text

TERMINAL = ("offer", "拒信")
BASE_SECONDS = {"投递中": 1800, "待核实": 1800, "已提交": 3600, "邮件已发送": 3600,
                "已送达": 7200, "已查看": 14400, "笔试": 21600, "面试": 21600,
                "需处理": 43200}
RECORD_STATUSES = ("投递中", "待核实", "已提交", "邮件已发送", "已送达", "已查看", "笔试", "面试", *TERMINAL)
NEXT = {
    "已提交": ("已送达", "已查看", "笔试", "面试", "offer", "拒信"),
    "邮件已发送": ("已送达", "已查看", "笔试", "面试", "offer", "拒信"),
    "已送达": ("已查看", "笔试", "面试", "offer", "拒信"),
    "已查看": ("笔试", "面试", "offer", "拒信"),
    "笔试": ("面试", "offer", "拒信"),
    "面试": ("offer", "拒信"),
}
SIGNALS = (
    ("已关闭", r"职位已(?:关闭|下线|结束)|岗位已下架|停止接收简历|no longer accepting applications", 0.9),
    ("面试", r"面试(?:邀请|安排|通知)|interview (?:invitation|scheduled)|已进入面试", 0.75),
    ("笔试", r"笔试(?:通知|安排)|online assessment|测评邀请", 0.72),
    ("offer", r"录用通知|offer (?:letter|granted)|已录用", 0.8),
    ("拒信", r"很遗憾|未通过|不予录用|unfortunately|not (?:be )?moving forward", 0.72),
    ("已查看", r"简历已(?:被)?查看|application (?:has been )?(?:viewed|reviewed)", 0.6),
)
HUMAN_ONLY = re.compile(r"请登录|登录后|验证码|captcha|短信验证|sign in to view|需要登录", re.I)
NOTICE = "官网只读回查的关键词启发式线索；需人工核对原文后确认，不会自动改写投递状态。"


def allowed(current, target):
    return target in NEXT.get(current, ())


def interval_seconds(status, failures=0, stale_days=0, jitter=0.0):
    """Denser right after submission, sparser when stale, with failure backoff."""
    if status in TERMINAL or status not in BASE_SECONDS:
        return 0
    base = BASE_SECONDS[status]
    factor = 2 ** min(max(0, failures), 4)
    staleness = 1 + min(max(0, stale_days) / 7, 3)
    return int(min(86400, max(300, base * factor * staleness * (1 + jitter))))


def plan(db, code, status, *, failures=0, stale_days=0, jitter=None, clock=timeline.utcnow):
    seconds = interval_seconds(status, failures, stale_days,
                               random.uniform(-0.15, 0.15) if jitter is None else jitter)
    if not seconds:
        db.execute("UPDATE watch_tasks SET enabled=0 WHERE key=?", ("progress:" + code,))
        return 0
    scheduler.schedule(db, "progress:" + code, "progress", code=code,
                       interval_seconds=seconds, due_at=clock(), clock=clock)
    return seconds


def staleness_days(stamp):
    try:
        moment = datetime.fromisoformat(str(stamp))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return max(0, (datetime.now(timezone.utc) - moment).days)
    except (TypeError, ValueError):
        return 0


def detect(text):
    found = []
    for status, pattern, confidence in SIGNALS:
        match = re.search(pattern, text or "", re.I)
        if not match:
            continue
        start, end = max(0, match.start() - 60), min(len(text), match.end() + 90)
        found.append(dict(inferred_status=status, confidence=confidence,
                          quote=" ".join(text[start:end].split())[:240]))
    return found


def check_site(db, code, job, *, fetcher=None):
    """Fetch one public page read-only; never logs in, clicks or submits."""
    url = job.get("target_url") or job.get("url") or ""
    try:
        public_url(url)
        text = (fetcher or page_text)(url)
    except (NeedsInput, OSError, ValueError) as exc:
        return dict(status="unavailable", reason=str(exc)[:300], added=0)
    if HUMAN_ONLY.search(text):
        return dict(status="needs-human", reason="官网要求登录或验证，请人工核对", added=0)
    try:
        verify_identity(text, job)
    except NeedsInput as exc:
        return dict(status="identity-unconfirmed", reason=str(exc)[:300], added=0)
    added = 0
    for signal in detect(text):
        payload = {**signal, "code": code, "url": url, "observed_at": timeline.utcnow(),
                   "notice": NOTICE, "source_kind": "官网只读回查"}
        seed = code + "|" + signal["inferred_status"] + "|" + signal["quote"]
        added += timeline.record_event(db, "watch",
                                      "官网线索 · " + signal["inferred_status"],
                                      code=code, source="watch", needs_review=True,
                                      confidence=signal["confidence"],
                                      dedupe_key="progress:" + hashlib.sha256(seed.encode()).hexdigest()[:28],
                                      payload=payload)
    return dict(status="ok", added=added, url=url)


def candidates(db, limit=100):
    rows = db.execute("""SELECT * FROM events WHERE kind='watch' AND needs_review=1
                         ORDER BY id DESC LIMIT ?""", (max(1, min(int(limit), 200)),)).fetchall()
    result = []
    for row in rows:
        item = {key: row[key] for key in row.keys()}
        item["payload"] = json.loads(item["payload"] or "{}")
        item["needs_review"] = bool(item["needs_review"])
        result.append(item)
    return result


def overview(db):
    tasks = {r["code"]: dict(r) for r in db.execute("SELECT * FROM watch_tasks WHERE kind='progress'")}
    pending = {}
    for item in candidates(db):
        pending[item["code"]] = pending.get(item["code"], 0) + 1
    rows = []
    for row in db.execute(f"SELECT * FROM items WHERE selected=1 OR status IN ({','.join('?' for _ in RECORD_STATUSES)})", RECORD_STATUSES):
        item = dict(row)
        plan_row = tasks.get(item["code"])
        item.update(next_check_at=plan_row["next_check_at"] if plan_row else None,
                    last_status=plan_row["last_status"] if plan_row else None,
                    failures=plan_row["failures"] if plan_row else 0,
                    stale_days=staleness_days(item.get("stamp")),
                    pending=pending.get(item["code"], 0),
                    can_advance=NEXT.get(item["status"], ()))
        rows.append(item)
    return rows


def confirm(db, event_id, target):
    """Human confirmation is the only way an automatic clue changes status."""
    row = db.execute("SELECT * FROM events WHERE id=? AND kind='watch' AND needs_review=1", (event_id,)).fetchone()
    if not row:
        raise ValueError("候选线索不存在或已处理")
    payload = json.loads(row["payload"] or "{}")
    code = payload.get("code") or row["code"]
    item = db.execute("SELECT status FROM items WHERE code=?", (code,)).fetchone()
    if not item:
        raise ValueError("岗位不在本机投递列表中")
    if not allowed(item["status"], target):
        raise ValueError("不允许从此状态推进到该状态")
    timeline.record_transition(db, code, item["status"], target,
                              reason="人工确认官网线索后更新进展")
    db.execute("UPDATE items SET status=?,stamp=? WHERE code=?",
               (target, datetime.now().isoformat(timespec="seconds"), code))
    payload.update(confirmed=True, confirmed_status=target, confirmed_at=timeline.utcnow())
    db.execute("UPDATE events SET needs_review=0,payload=? WHERE id=?",
               (json.dumps(payload, ensure_ascii=False, sort_keys=True), event_id))
    plan(db, code, target)
    return target


def reject(db, event_id):
    row = db.execute("SELECT * FROM events WHERE id=? AND kind='watch' AND needs_review=1", (event_id,)).fetchone()
    if not row:
        raise ValueError("候选线索不存在或已处理")
    payload = json.loads(row["payload"] or "{}")
    payload.update(rejected=True)
    db.execute("UPDATE events SET needs_review=0,payload=? WHERE id=?",
               (json.dumps(payload, ensure_ascii=False, sort_keys=True), event_id))


def manual(db, code, target, reason=""):
    row = db.execute("SELECT status FROM items WHERE code=?", (code,)).fetchone()
    if not row:
        raise ValueError("岗位不在本机投递列表中")
    if not allowed(row["status"], target):
        raise ValueError("不允许从此状态推进到该状态")
    timeline.record_transition(db, code, row["status"], target, reason="人工登记进展")
    timeline.record_event(db, "manual", "人工登记进展 · " + target, code=code, source="user",
                          payload={"reason": reason})
    db.execute("UPDATE items SET status=?,stamp=? WHERE code=?",
               (target, datetime.now().isoformat(timespec="seconds"), code))
    plan(db, code, target)
    return target


def make_handler(state_path, jobs_provider):
    import sqlite3
    from contextlib import closing

    def progress(task):
        code = task.get("code") or ""
        if not code:
            return "no-code"
        with closing(sqlite3.connect(str(state_path()), timeout=30)) as db:
            db.row_factory = sqlite3.Row
            with db:
                job = jobs_provider(code)
                result = check_site(db, code, job) if job else dict(status="no-job", added=0)
                row = db.execute("SELECT status,stamp FROM items WHERE code=?", (code,)).fetchone()
                task_row = db.execute("SELECT failures FROM watch_tasks WHERE key=?", ("progress:" + code,)).fetchone()
                if row:
                    plan(db, code, row["status"], failures=task_row["failures"] if task_row else 0,
                         stale_days=staleness_days(row["stamp"]))
                return f"{result['status']},added={result.get('added',0)}"
    return progress
