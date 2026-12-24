"""Graduation-window eligibility, company policies and local application limits.

This module is offline by design: rules are entered or confirmed by the user, and
automatic extraction only ever proposes a candidate rule. A company's official
application counter is never visible to us, so attempts are explicitly labelled
as a local record rather than a guarantee.
"""
import json
import re
from datetime import date, datetime, timedelta, timezone

from src.tracking.timeline import utcnow

DEFAULT_OFFSET = "+08:00"
VERIFIED = "符合"
REJECTED = "不符合"
UNCERTAIN = "需人工核实"
STATUSES = (VERIFIED, REJECTED, UNCERTAIN)
OFFSET = re.compile(r"^([+-])(?:0\d|1[0-4]):([0-5]\d)$")
WINDOW = re.compile(
    r"((?:20\d{2})\s*年\s*(?:1[0-2]|[1-9])\s*月[^，。；;]{0,12}?"
    r"(?:至|到|—|-|~|～)\s*(?:20\d{2})\s*年\s*(?:1[0-2]|[1-9])\s*月)[^。；;]{0,30}?毕业")
SEASON = re.compile(r"(?:20\d{2})\s*届")


def offset_hours(text):
    match = OFFSET.fullmatch(str(text or "").strip())
    if not match:
        return 0.0
    sign = 1 if match.group(1) == "+" else -1
    return sign * (int(match.group(0)[1:3]) + int(match.group(2)) / 60)


def create_tables(db):
    db.execute("""CREATE TABLE IF NOT EXISTS candidate_profile(
                   id INTEGER PRIMARY KEY CHECK(id=1), graduation_start TEXT DEFAULT '',
                   graduation_end TEXT DEFAULT '', degree TEXT DEFAULT '',
                   available_at TEXT DEFAULT '', utc_offset TEXT DEFAULT '+08:00',
                   updated_at TEXT DEFAULT '')""")
    db.execute("""CREATE TABLE IF NOT EXISTS company_policies(
                   id INTEGER PRIMARY KEY, company TEXT NOT NULL, season TEXT NOT NULL,
                   window_start TEXT DEFAULT '', window_end TEXT DEFAULT '',
                   max_attempts INTEGER DEFAULT 0, cooldown_days INTEGER DEFAULT 0,
                   evidence TEXT DEFAULT '', source_url TEXT DEFAULT '',
                   observed_at TEXT DEFAULT '', confidence REAL DEFAULT 1.0,
                   confirmed INTEGER DEFAULT 0, UNIQUE(company,season))""")
    db.execute("""CREATE TABLE IF NOT EXISTS attempts(
                   id INTEGER PRIMARY KEY, company TEXT NOT NULL, season TEXT DEFAULT '',
                   code TEXT DEFAULT '', channel TEXT DEFAULT '', submitted_at TEXT NOT NULL,
                   source TEXT DEFAULT '', dedupe_key TEXT UNIQUE)""")
    db.execute("CREATE INDEX IF NOT EXISTS attempts_company ON attempts(company,season)")


def _date(value):
    if not value:
        return None
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError:
        raise ValueError("日期需为 YYYY-MM-DD 格式")


def profile(db):
    row = db.execute("SELECT * FROM candidate_profile WHERE id=1").fetchone()
    data = {key: row[key] for key in row.keys()} if row else {}
    for key in ("graduation_start", "graduation_end", "degree", "available_at", "updated_at"):
        data.setdefault(key, "")
    data.setdefault("utc_offset", DEFAULT_OFFSET)
    data["configured"] = bool(data["graduation_start"] and data["graduation_end"])
    return data


def save_profile(db, data):
    start = _date(data.get("graduation_start"))
    end = _date(data.get("graduation_end"))
    available = _date(data.get("available_at"))
    if bool(start) != bool(end):
        raise ValueError("毕业时间区间的起止日期需同时填写")
    if start and end and start > end:
        raise ValueError("毕业时间区间的起始日期不能晚于结束日期")
    offset = (data.get("utc_offset") or DEFAULT_OFFSET).strip()
    if not OFFSET.fullmatch(offset):
        raise ValueError("时区需为 UTC 偏移，如 +08:00 或 -05:00")
    values = (start.isoformat() if start else "", end.isoformat() if end else "",
              str(data.get("degree") or "")[:80], available.isoformat() if available else "",
              offset, utcnow())
    db.execute("""INSERT INTO candidate_profile(id,graduation_start,graduation_end,degree,
                   available_at,utc_offset,updated_at) VALUES(1,?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET graduation_start=excluded.graduation_start,
                   graduation_end=excluded.graduation_end,degree=excluded.degree,
                   available_at=excluded.available_at,utc_offset=excluded.utc_offset,
                   updated_at=excluded.updated_at""", values)


def policies(db):
    return [dict(r) for r in db.execute("SELECT * FROM company_policies ORDER BY confirmed DESC,company,season")]


def save_policy(db, data):
    company = str(data.get("company") or "").strip()
    season = str(data.get("season") or "").strip()
    if not company or not season or len(company) > 120 or len(season) > 40:
        raise ValueError("请填写公司名称与招聘届次")
    start, end = _date(data.get("window_start")), _date(data.get("window_end"))
    if bool(start) != bool(end):
        raise ValueError("毕业认定窗口的起止日期需同时填写")
    if start and end and start > end:
        raise ValueError("毕业认定窗口的起始日期不能晚于结束日期")
    limits = []
    for key in ("max_attempts", "cooldown_days"):
        try:
            value = int(data.get(key) or 0)
        except (TypeError, ValueError):
            raise ValueError("投递次数与冷却天数需为整数")
        if value < 0 or value > 999:
            raise ValueError("投递次数与冷却天数需在 0–999 之间")
        limits.append(value)
    confidence = float(data.get("confidence") or 0.5)
    if not 0 <= confidence <= 1:
        raise ValueError("置信度需在 0 与 1 之间")
    db.execute("""INSERT INTO company_policies(company,season,window_start,window_end,
                   max_attempts,cooldown_days,evidence,source_url,observed_at,confidence,confirmed)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(company,season) DO UPDATE SET
                   window_start=excluded.window_start,window_end=excluded.window_end,
                   max_attempts=excluded.max_attempts,cooldown_days=excluded.cooldown_days,
                   evidence=excluded.evidence,source_url=excluded.source_url,
                   observed_at=excluded.observed_at,confidence=excluded.confidence,
                   confirmed=excluded.confirmed""",
               (company, season, start.isoformat() if start else "", end.isoformat() if end else "",
                limits[0], limits[1], str(data.get("evidence") or "")[:600],
                str(data.get("source_url") or "")[:400], utcnow(), confidence,
                int(bool(data.get("confirmed")))))


def policy_for(db, company, season=""):
    rows = db.execute("""SELECT * FROM company_policies WHERE company=?
                         ORDER BY confirmed DESC, id DESC""", (company,)).fetchall()
    for row in rows:
        if not season or not row["season"] or row["season"] == season:
            return dict(row)
    return None


def evaluate(job, profile_data, policy):
    """Three-state verdict with the exact rule and evidence used."""
    result = dict(status=UNCERTAIN, reason="", evidence="", source_url="",
                  observed_at="", policy_id=None, confidence=0.0)
    if not profile_data.get("configured"):
        result["reason"] = "请先在个人材料填写毕业时间区间"
        return result
    if not policy or not policy.get("window_start") or not policy.get("window_end"):
        result["reason"] = "尚未确认该公司的毕业时间认定规则"
        return result
    season = str(job.get("graduation") or "").strip()
    if season and policy["season"] and season != policy["season"]:
        result["reason"] = f"岗位届次 {season} 与已确认规则 {policy['season']} 不一致"
        return result
    if not policy["confirmed"]:
        result["reason"] = "规则为自动提取的候选，需人工确认后才会给出结论"
        result["evidence"] = policy["evidence"]
        result["source_url"] = policy["source_url"]
        return result
    result.update(evidence=policy["evidence"], source_url=policy["source_url"],
                  observed_at=policy["observed_at"], policy_id=policy["id"],
                  confidence=policy["confidence"])
    start, end = date.fromisoformat(policy["window_start"]), date.fromisoformat(policy["window_end"])
    mine = (date.fromisoformat(profile_data["graduation_start"]),
            date.fromisoformat(profile_data["graduation_end"]))
    rule = f"公司认定 {policy['season']} 为 {policy['window_start']}～{policy['window_end']} 期间毕业"
    if start <= mine[0] and mine[1] <= end:
        result.update(status=VERIFIED, reason=rule + f"；你的毕业区间 {mine[0]}～{mine[1]} 落在窗口内")
    else:
        result.update(status=REJECTED, reason=rule + f"；你的毕业区间 {mine[0]}～{mine[1]} 不在窗口内")
    return result


WINDOW_PARTS = re.compile(r"(20\d{2})\s*年\s*(1[0-2]|[1-9])\s*月")


def suggest_from_text(text):
    """Propose an unconfirmed rule from a job description; never writes to the DB."""
    text = str(text or "")
    found = WINDOW.search(text)
    if not found:
        return None
    parts = WINDOW_PARTS.findall(found.group(1))
    if len(parts) != 2:
        return None
    (y1, m1), (y2, m2) = parts
    season = SEASON.search(text)
    return dict(window_start=f"{y1}-{int(m1):02d}-01",
                window_end=_last_day(int(y2), int(m2)).isoformat(),
                season=season.group(0).replace(" ", "") if season else "",
                evidence=found.group(0)[:120], confidence=0.5, confirmed=False)


def _last_day(y, m):
    if m == 12:
        return date(y, 12, 31)
    return date(y, m + 1, 1) - timedelta(days=1)


def record_attempt(db, job, *, dedupe_key, source="workbench"):
    db.execute("""INSERT OR IGNORE INTO attempts(company,season,code,channel,submitted_at,source,dedupe_key)
                  VALUES(?,?,?,?,?,?,?)""",
               (job.get("company", ""), str(job.get("graduation") or ""), job.get("code", ""),
                job.get("channel", ""), utcnow(), source, dedupe_key))


def archive_key(path, root):
    return "archive:" + path.relative_to(root).as_posix()


def seed_attempts(db, archive_root):
    """Backfill local attempts from existing submission archives (real evidence only)."""
    from pathlib import Path
    root = Path(archive_root)
    if not root.is_dir():
        return 0
    added = 0
    for path in sorted(root.rglob("投递记录.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(record, dict) or not record.get("company"):
            continue
        if record.get("status") in ("需处理", "待核实"):
            continue
        key = archive_key(path, root)
        changed = db.execute("""INSERT OR IGNORE INTO attempts
            (company,season,code,channel,submitted_at,source,dedupe_key) VALUES(?,?,?,?,?,?,?)""",
            (record["company"], "", str(record.get("code") or ""), str(record.get("channel") or ""),
             str(record.get("created_at") or utcnow()), "archive", key))
        added += changed.rowcount
    return added


def check_attempts(db, job, policy):
    """Return (allowed, reason, count) before an irreversible submission."""
    company = str(job.get("company") or "")
    season = str(job.get("graduation") or "")
    rows = db.execute("""SELECT submitted_at FROM attempts WHERE company=?
                         AND (season='' OR season=?) ORDER BY submitted_at""",
                      (company, season)).fetchall() if company else []
    count = len(rows)
    if not policy:
        return True, "暂无该公司的投递次数规则（本地记录，以官方为准）", count
    limit, cooldown = policy["max_attempts"], policy["cooldown_days"]
    if limit and count >= limit:
        return False, f"该公司本招聘季已有 {count} 次投递记录，达到上限 {limit} 次（本地记录，以官方为准）", count
    if cooldown and rows:
        try:
            last = datetime.fromisoformat(rows[-1]["submitted_at"])
            if last.tzinfo is None:
                last = last.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) - last < timedelta(days=cooldown):
                return False, f"距上次同公司投递未过 {cooldown} 天冷却期（本地记录，以官方为准）", count
        except ValueError:
            return False, "上次投递时间无法解析，请人工核实后再投递", count
    return True, f"本地记录 {count} 次投递（以官方计数为准）", count
