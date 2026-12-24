"""Local searchable catalogue, daily digest and job details for Resume Workbench."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
import csv
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import hashlib
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from datetime import timedelta
import requests
import company_sizes
from jobradar.normalize import normalize_degree

from sources import ROOT, DAY, NOW, Job, discover_jobs, local, opencli, queries, radar_jobs, stated_pay, run_tool

OUT = ROOT / "岗位简报"
DATA = ROOT / "data"
FILTERS = ROOT / "筛选条件.json"
COLUMNS = list(Job.__dataclass_fields__)
HEADERS = {"code":"编号","region":"地区","category":"职类","kind":"招聘类型","title":"岗位","company":"公司",
           "size":"公司规模","city":"城市","pay":"薪资","degree":"学历","graduation":"届次","posted":"发布日期",
           "deadline":"截止日期","observed":"来源观测日期","first":"本地首次收录","url":"招聘原文"}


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


def sync_radar(db):
    # The lease keeps the jobs and text databases on the same published generation.
    with local.snapshot(), local.db("jobs") as upstream:
        generation = local.data_dir().name
        as_of = upstream.execute("SELECT max(last_seen) FROM job").fetchone()[0]
        prior = db.execute("SELECT value FROM metadata WHERE key='radar_generation'").fetchone()
        if not prior or prior[0] != generation:
            with local.db("text") as descriptions:
                save(db, radar_jobs(upstream, stated_pay(descriptions)))
            # Some closed entries predate source_listings. Generate both possible regional
            # IDs so those legacy records (including bookmarks) receive the same signal.
            def states():
                for ref, closed in upstream.execute("SELECT id,closed_at IS NOT NULL FROM job"):
                    suffix = hashlib.sha256(("job_radar|" + ref).encode()).hexdigest()[:14].upper()
                    for region in ("CN", "HK"):
                        yield region+"-"+suffix, closed
            db.executemany("INSERT OR REPLACE INTO radar_state VALUES(?,?)", states())
            db.execute("INSERT OR REPLACE INTO metadata VALUES('radar_generation',?)",(generation,))
    return f"job_radar 已同步，快照最近观测 {as_of}。"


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


def update_radar():
    try:
        run_tool("jobradar","update","--plain-text","--no-index","--keep","2",timeout=1800)
    except RuntimeError as exc:
        if "无法核实远端完整性清单" not in str(exc):
            raise
        run_tool("python","-X","utf8",str(ROOT/"radar_release.py"),timeout=1800)
        return "job_radar 默认清单不可用，已通过官方发布页校验数据并同步。"


def refresh(db, cached=False):
    batch,messages = discover_jobs()
    if not cached:
        try:
            recovery = update_radar()
            if recovery:
                messages.append(recovery)
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
            messages.append(f"job_radar 下载失败，尝试使用本地已验证快照。{exc}")
    try:
        company_sizes.refresh(db)
    except (requests.RequestException, ValueError) as exc:
        messages.append(f"公司规模资料更新失败，沿用已有资料。{exc}")
    with db:
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        db.execute("SAVEPOINT radar_import")
        try:
            messages.append(sync_radar(db))
        except (local.NoData, OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
            db.execute("ROLLBACK TO radar_import")
            messages.append(f"job_radar 导入失败，保留此前岗位。{exc}")
        finally:
            db.execute("RELEASE radar_import")
        save(db, batch)
        apply_visibility(db)
        messages.append(f"OpenCLI 与 JobSpy 本次返回 {len(batch)} 条来源记录，已与 job_radar 合并去重。")
        db.execute("INSERT OR REPLACE INTO metadata VALUES('status',?)", (json.dumps(messages, ensure_ascii=False),))
    return messages


def read_filters(args):
    cfg = json.loads(FILTERS.read_text(encoding="utf-8-sig"))
    for name in cfg:
        value = getattr(args, name, None)
        if value is not None:
            cfg[name] = value
    return cfg


def degree_label(raw):
    return normalize_degree(raw) or raw


def degree_clause(db, selected):
    wanted = {degree_label(raw) for raw in selected}
    values = [raw for (raw,) in db.execute("SELECT DISTINCT degree FROM jobs")
              if raw and degree_label(raw) in wanted]
    return ("degree IN (" + ",".join("?" for _ in values) + ")" if values else "0"), values


def search(db, cfg):
    clauses, params = ["active=1", "(deadline='' OR deadline>=?)"], [DAY]
    for key, column in {"regions":"region","cities":"city","categories":"category","types":"kind",
                        "keywords":"title","graduations":"graduation"}.items():
        values = cfg.get(key, [])
        if values:
            clauses.append("("+" OR ".join(f"instr(lower({column}),lower(?))>0" for _ in values)+")")
            params.extend(values)
    if cfg.get("degrees"):
        clause, values = degree_clause(db, cfg["degrees"])
        clauses.append(clause)
        params.extend(values)
    for term in cfg.get("exclude", []):
        clauses.append("instr(lower(title),lower(?))=0")
        params.append(term)
    if cfg.get("posted_since"):
        clauses.append("posted>=?")
        params.append(cfg["posted_since"])
    if not cfg.get("include_unknown_pay", True):
        clauses.append("low IS NOT NULL")
    thresholds = defaultdict(list)
    for unit, minimum in cfg.get("salary_min", {}).items():
        currency, period = unit.split("/")
        thresholds[currency].append((period, minimum))
    for currency, floors in thresholds.items():
        comparisons = " OR ".join("(period=? AND low>=?)" for _ in floors)
        clauses.append(f"(low IS NULL OR currency!=? OR {comparisons})")
        params.append(currency)
        for period, minimum in floors:
            params.extend((period, minimum))
    sizes = cfg.get("sizes", [])
    if sizes:
        clauses.append("COALESCE(s.size,'规模未知') IN ("+",".join("?" for _ in sizes)+")")
        params.extend(sizes)
    sql = "SELECT jobs.*,COALESCE(s.size,'规模未知') AS size FROM jobs LEFT JOIN company_sizes s ON s.employer=jobs.company WHERE " + " AND ".join(clauses)
    sql += " ORDER BY first DESC, observed DESC, posted DESC, company, title, code"
    return db.execute(sql, params)


def display(row):
    d = dict(row)
    d["region"] = {"HK":"香港","CN":"大陆"}[row["region"]]
    unit = {"monthly":"月","daily":"日","hourly":"时","yearly":"年","weekly":"周"}.get(row["period"], row["period"])
    if row["low"] is None:
        d["pay"] = "未披露"
    else:
        high = f"–{row['high']:g}" if row["high"] not in (None, row["low"]) else ""
        d["pay"] = f"{row['currency']} {row['low']:g}{high}/{unit}"
    return d


def safe_cell(value):
    s = str(value or "")
    return "'"+s if s.lstrip().startswith(("=", "+", "-", "@")) else s


def line(r):
    return f"- {r['code']} · {r['title']} · {r['company']} · {r['city']} · {r['kind']} · {r['pay']} · 截止 {r['deadline'] or '未披露'} · [原文]({r['url']})"


def report(db, cfg):
    OUT.mkdir(exist_ok=True)
    status = db.execute("SELECT value FROM metadata WHERE key='status'").fetchone()
    notes = json.loads(status[0]) if status else []
    counts, added, categories = Counter(), Counter(), Counter()
    samples, urgent = defaultdict(list), []
    focus = cfg.get("daily_recommendations", {})
    cities = focus.get("mainland_cities", [])
    nationwide = not cities or NOW.month in focus.get("nationwide_months", [])
    include_hk = focus.get("include_hong_kong", True)
    scope = ("全国" if nationwide else "、".join(cities)) + ("＋香港" if include_hk else "")
    soon = (NOW.date()+timedelta(days=7)).isoformat()
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8-sig", newline="", dir=OUT,
                                     delete=False, suffix=".csv") as f:
        writer = csv.writer(f)
        writer.writerow(HEADERS.values())
        for row in search(db, cfg):
            d = display(row)
            writer.writerow(safe_cell(d[key]) for key in HEADERS)
            if row["region"] == "HK":
                if not include_hk:
                    continue
            elif not nationwide and not any(city in row["city"] for city in cities):
                continue
            counts[d["region"]] += 1
            categories[d["category"]] += 1
            is_new = row["first"] == DAY
            added[d["region"]] += is_new
            near = DAY <= d["deadline"] <= soon
            if near:
                urgent.append((d["deadline"],d["code"],line(d)))
            priority_city = row["region"] == "CN" and any(city in row["city"] for city in cities)
            bucket = d["region"]
            if priority_city:
                bucket = "优先城市"
                if d["kind"] == ("校招" if nationwide else "实习"):
                    bucket = "优先岗位"
            group = samples[(d["category"],bucket)]
            if (is_new or near) and len(group)<3:
                group.append(line(d))
    os.replace(f.name, OUT / "全部岗位.csv")
    text = [f"# {DAY} 岗位简报", "", f"今日推荐范围为{scope}。首次收录按本地建库日期统计。招聘状态以原文为准。", "",
            "｜".join(f"{r}收录 {counts[r]:,} 条，本日首次收录 {added[r]:,} 条" for r in ("大陆","香港")),
            "", "[下载可筛选的完整清单](全部岗位.csv)", "", "## 未来七天截止", "",
            f"共 {len(urgent)} 条。以下优先列出截止最早的岗位。", *[s for _,_,s in sorted(urgent)[:10]],
            "", "## 按职类浏览", ""]
    for cat, count in categories.most_common():
        cn, hk = samples[(cat,"大陆")], samples[(cat,"香港")]
        local = samples[(cat,"优先岗位")] + samples[(cat,"优先城市")]
        preview = (local[:1]+hk[:1]+cn[:1]+local[1:]+cn[1:]+hk[1:])[:3]
        text.extend([f"### {cat}（{count:,} 条）", "", *(preview or ["本日无新增或临期预览。"]), ""])
    text.extend(["## 数据源", "", *["- "+note for note in notes]])
    path = OUT / (DAY+".md")
    with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",dir=OUT,delete=False) as f:
        f.write("\n".join(text)+"\n")
    os.replace(f.name,path)
    print(text[4], "\n", path)
    for note in notes:
        print(note)


def detail(db, code, *, fetch_missing=True):
    row = db.execute("SELECT * FROM jobs WHERE code=?",(code.upper(),)).fetchone()
    if not row:
        raise SystemExit("未找到该编号")
    d = display(row)
    if d["source"]=="job_radar":
        with local.snapshot(), local.db("jobs") as jobs, local.db("text") as text:
            info = queries.get_job(jobs,text,d["ref"])
            if info:
                d["scope"] = {"source_notice":"招聘公告","project_listing":"项目职位列表"}.get(info.get("url_scope"),"岗位来源")
                d["source_kind"] = info.get("source_kind")
                d["text_observed_at"] = info.get("text_observed_at")
                if info.get("closed_at"):
                    d["active"] = 0
                d["description"] = "\n".join(filter(None,(info.get("description"),info.get("requirements"))))
                d["url"] = info.get("url") or d["url"]
    platforms = {"opencli_boss": "boss", "opencli_51job": "51job"}
    if fetch_missing and d["source"] in platforms and not d["description"]:
        try:
            results = opencli("detail", d["ref"], platform=platforms[d["source"]])
            if results:
                d["description"] = results[0].get("description") or ""
                if d["description"]:
                    with closing(connect()) as writer, writer:
                        writer.execute("UPDATE jobs SET description=? WHERE code=? AND source=?",
                                       (d["description"], d["code"], d["source"]))
        except (RuntimeError, OSError, ValueError, sqlite3.Error, subprocess.TimeoutExpired) as exc:
            d["detail_warning"] = f"本次未能读取 {platforms[d['source']]} 职位正文。{exc}"
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='source_listings'").fetchone():
        d["sources"] = [dict(r) for r in db.execute(
            "SELECT source,url,observed FROM source_listings WHERE code=? ORDER BY source,url",(d["code"],))]
    if not d.get("sources"):
        d["sources"] = [{key:d[key] for key in ("source","url","observed")}]
    return d


def main():
    p = argparse.ArgumentParser()
    p.add_argument("action",choices=["refresh","report","search","show","jd"])
    p.add_argument("code",nargs="?")
    p.add_argument("--cached-radar",action="store_true")
    for key in ["regions","cities","categories","types","keywords","exclude","degrees","graduations","sizes"]:
        p.add_argument("--"+key,nargs="+")
    p.add_argument("--posted-since")
    p.add_argument("--limit",type=int,default=30)
    args = p.parse_args()
    with closing(connect()) as db:
        if args.action=="refresh":
            refresh(db,args.cached_radar)
        if args.action in ("refresh","report"):
            report(db,read_filters(args))
        elif args.action=="search":
            import itertools
            for r in itertools.islice(search(db,read_filters(args)),args.limit):
                print(line(display(r)))
        else:
            if not args.code:
                p.error("请提供岗位编号")
            d = detail(db,args.code)
            if args.action=="show":
                print(json.dumps(d,ensure_ascii=False,indent=2))
            else:
                if not d["description"]:
                    raise SystemExit("岗位正文字段缺失，请读取招聘原文："+d["url"])
                folder = ROOT / "投递材料" / d["code"]
                folder.mkdir(parents=True,exist_ok=True)
                path = folder / "岗位原文.txt"
                path.write_text("\n".join((d["title"],d["company"],d["url"],d["description"])),encoding="utf-8")
                print(path)


if __name__=="__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()

