"""SQLite schema, stable cross-provider identities and listing visibility."""
import hashlib
import sqlite3
import unicodedata
from datetime import timedelta
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from src.catalog import company_sizes

from .model import Job
from .runtime import DATA, DAY, NOW

COLUMNS = list(Job.__dataclass_fields__)


def connect(data_dir=None):
    data_dir = DATA if data_dir is None else data_dir
    data_dir.mkdir(exist_ok=True)
    db = sqlite3.connect(data_dir / "jobs.sqlite", timeout=120)
    db.row_factory = sqlite3.Row
    fields = ", ".join(f"{col} {'REAL' if col in ('low','high') else 'TEXT'}" for col in COLUMNS)
    db.execute(f"CREATE TABLE IF NOT EXISTS jobs(code TEXT PRIMARY KEY, first TEXT, active INTEGER, {fields})")
    db.execute("CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY, value TEXT)")
    db.execute("""CREATE TABLE IF NOT EXISTS source_listings (
        listing_code TEXT PRIMARY KEY, code TEXT NOT NULL, region TEXT NOT NULL, source TEXT NOT NULL,
        url TEXT NOT NULL, normalized_url TEXT NOT NULL, signature TEXT NOT NULL, observed TEXT NOT NULL)""")
    if 'role_key' not in {r[1] for r in db.execute('PRAGMA table_info(source_listings)')}:
        db.execute("ALTER TABLE source_listings ADD COLUMN role_key TEXT NOT NULL DEFAULT ''")
        for row in db.execute("""SELECT DISTINCT j.code, j.company, j.title, j.city FROM jobs j
                              JOIN source_listings s ON s.code=j.code""").fetchall():
            db.execute("UPDATE source_listings SET role_key=? WHERE code=?",
                       (role_key(row["company"],row["title"],row["city"]),row["code"]))
    db.execute("CREATE INDEX IF NOT EXISTS source_listings_url ON source_listings(region,normalized_url)")
    db.execute("CREATE INDEX IF NOT EXISTS source_listings_key ON source_listings(region,signature)")
    db.execute("CREATE INDEX IF NOT EXISTS source_listings_role ON source_listings(region,role_key)")
    db.execute("CREATE INDEX IF NOT EXISTS source_listings_code ON source_listings(code)")
    db.execute("CREATE TABLE IF NOT EXISTS radar_state(listing_code TEXT PRIMARY KEY, closed INTEGER NOT NULL)")
    company_sizes.create_table(db)
    return db


def role_key(company, title, city):
    if company in ("", "未披露") or not title or not city:
        return ""
    return "|".join(" ".join(unicodedata.normalize("NFKC",x).casefold().split()) for x in (company,title,city))


def save(db, batch):
    columns = ",".join(COLUMNS)
    updates = ",".join(f"{col}=excluded.{col}" for col in COLUMNS)
    sql = f"INSERT INTO jobs(code,first,active,{columns}) VALUES(:code,:first,1,{','.join(':'+c for c in COLUMNS)}) ON CONFLICT(code) DO UPDATE SET active=1,{updates}"
    for job in batch:
        native, row = job.record()
        parsed = urlsplit(job.url)
        clean_query = [(k,v) for k,v in parse_qsl(parsed.query,keep_blank_values=True)
                       if not k.lower().startswith("utm_") and k.lower() not in ("trk","trackingid","refid","from")]
        normalized = urlunsplit((parsed.scheme,parsed.netloc.lower(),parsed.path.rstrip("/"),urlencode(sorted(clean_query)),""))
        signature = ""
        if job.company and job.company != "未披露" and len(job.description.strip()) >= 80:
            # Identical title alone could be a different team or business unit.
            pieces = [job.company,job.title,job.city,job.description]
            text_key = "|".join("".join(unicodedata.normalize("NFKC",x).casefold().split()) for x in pieces)
            signature = hashlib.sha256(text_key.encode()).hexdigest()
        known = db.execute("SELECT code FROM source_listings WHERE listing_code=?",(native,)).fetchone()
        code = known[0] if known else native
        role = role_key(job.company,job.title,job.city)
        if not known and not db.execute("SELECT 1 FROM jobs WHERE code=?",(native,)).fetchone():
            matches = db.execute("""SELECT code FROM source_listings WHERE region=? AND normalized_url=?
                AND (source!=? OR role_key=?)
                UNION SELECT code FROM source_listings WHERE region=? AND signature=?
                AND signature!='' AND source!=? LIMIT 2""",
                (job.region,normalized,job.source,role,job.region,signature,job.source)).fetchall()
            if not matches and role:
                # A BOSS search card may have no full description until the
                # details page is opened. Match an unambiguous exact role on
                # another platform, excluding generic titles and known conflicts.
                generic = row["title"].strip().casefold() in {"实习生","实习","intern","internship","管培生","工程师"}
                if not generic:
                    matches = db.execute("""SELECT DISTINCT s.code FROM source_listings s
                        WHERE s.region=? AND s.role_key=? AND s.source!=?
                        AND (s.signature='' OR ?='') AND s.observed>=?
                        AND NOT EXISTS(SELECT 1 FROM source_listings o WHERE o.code=s.code AND o.source=?)
                        LIMIT 2""",(job.region,role,job.source,signature,
                                    (NOW.date()-timedelta(days=14)).isoformat(),job.source)).fetchall()
            if len(matches)==1:
                code = matches[0][0]
        db.execute("""INSERT INTO source_listings VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(listing_code)
            DO UPDATE SET url=excluded.url, normalized_url=excluded.normalized_url,
            signature=CASE WHEN excluded.signature='' THEN signature ELSE excluded.signature END,
            role_key=excluded.role_key,observed=excluded.observed""",
            (native,code,job.region,job.source,job.url,normalized,signature,job.observed,role))
        if code == native:
            if not row["description"]:
                previous = db.execute("SELECT description FROM jobs WHERE code=?",(code,)).fetchone()
                if previous:
                    row["description"] = previous[0]
            db.execute(sql,dict(row,code=code,first=DAY))
        else:
            db.execute("""UPDATE jobs SET active=1,observed=max(observed,?),
                       description=CASE WHEN description='' THEN ? ELSE description END WHERE code=?""",
                       (job.observed,job.description,code))


def apply_visibility(db):
    cutoff = (NOW.date()-timedelta(days=14)).isoformat()
    db.execute("""UPDATE jobs SET active=0 WHERE source!='job_radar' AND observed<?
                  AND code NOT IN (SELECT s.code FROM source_listings s JOIN radar_state r
                    ON s.listing_code=r.listing_code WHERE r.closed=0)""", (cutoff,))
    # Apply confirmed closures after every provider, even if another search still
    # returns an old advertisement. Keep the row and its stable application ID.
    db.execute("""UPDATE jobs SET active=0 WHERE active=1 AND code IN (
        SELECT coalesce(s.code,r.listing_code) FROM radar_state r LEFT JOIN source_listings s
        ON s.listing_code=r.listing_code WHERE r.closed=1
        EXCEPT SELECT s.code FROM source_listings s JOIN radar_state r
        ON s.listing_code=r.listing_code WHERE r.closed=0)""")
    db.execute("""UPDATE jobs SET active=0 WHERE active=1 AND
        (company LIKE '%仟弈%' OR company LIKE '%T-Chef%'
         OR (region='CN' AND (company LIKE '%智谷天厨%' OR company LIKE '%弋图科技%')))""")
