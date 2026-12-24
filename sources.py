"""Normalize public job_radar snapshots and JobSpy records."""
import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from importlib.metadata import distribution
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import certifi
from jobradar import local
from jobradar.core import queries

ROOT = Path(__file__).resolve().parent
os.environ["JOBRADAR_HOME"] = str(ROOT / "data/radar")
NOW = datetime.now(timezone(timedelta(hours=8)))
DAY = NOW.date().isoformat()
BIN = Path(sys.executable).parent


def run_tool(tool, *args, timeout=300):
    result = subprocess.run([str(BIN / (tool + ".exe")), *args], cwd=ROOT,
                            env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"},
                            capture_output=True, encoding="utf-8", errors="replace", timeout=timeout,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout)[-1200:].strip())
    return result.stdout, result.stderr.strip()


@dataclass
class Job:
    region: str
    source: str
    ref: str
    title: str
    company: str
    city: str
    category: str
    kind: str
    url: str
    posted: str = ""
    deadline: str = ""
    observed: str = ""
    degree: str = ""
    graduation: str = ""
    low: float | None = None
    high: float | None = None
    currency: str = ""
    period: str = ""
    description: str = ""

    def record(self):
        key = self.source + "|" + self.ref
        code = self.region + "-" + hashlib.sha256(key.encode()).hexdigest()[:14].upper()
        return code, asdict(self)


@lru_cache
def domestic_names():
    names = set("全国 中国 中国大陆 内地 大陆 北京 上海 重庆 天津 广西 西藏 宁夏 内蒙古 新疆 香港".split())
    with distribution("cpca").locate_file("cpca/resources/adcodes.csv").open(encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            if row["adcode"][:2] not in {"71", "81", "82"}:
                name = row["name"]
                names.update((name, re.sub(r"(省|市|地区|盟)$", "", name)))
    return names


@lru_cache(maxsize=16000)
def locations(raw):
    cities = json.loads(raw)
    found = [s for s in cities if s in domestic_names() or s in ("中国香港", "Hong Kong")]
    return "、".join(found)


GROUPS = {
    "软件与数据": r"software|developer|cyber|data |information technology|programmer|算法|软件|数据|后端|前端|运维",
    "工程研发": r"engineer|electri|mechanic|research|工程师|研发|机械|电气",
    "制造与质量": r"manufactur|quality|production|工艺|质量|生产|设备",
    "金融与咨询": r"bank|financ|account|audit|advisory|consultan|investment|财务|审计|投资|银行|咨询",
    "产品与运营": r"product|operation|project manag|产品|运营|项目管理",
    "市场与销售": r"marketing|sales|retail|business development|市场|销售|零售",
    "职能与管培": r"trainee|human resource|admin|legal|secretar|人力|管培|行政|法务",
    "教育与医疗": r"teach|nurs|medical|clinic|education|教师|医药|临床",
    "设计": r"design|设计",
}


def category(title, upstream=""):
    for group, pattern in GROUPS.items():
        if re.search(pattern, title, re.I):
            return group
    return {"技术":"软件与数据", "工程制造":"制造与质量", "金融":"金融与咨询", "职能":"职能与管培",
            "管培":"职能与管培", "产品":"产品与运营", "运营":"产品与运营", "市场销售":"市场与销售",
            "门店零售":"市场与销售", "医药":"教育与医疗", "设计":"设计"}.get(upstream, upstream or "其他")


PAY_LINE = re.compile(
    r"(?:^|\n)\s*(?:薪资待遇|薪资|工资|实习津贴|月薪|日薪)\s*[:：]\s*"
    r"(?P<currency>人民币|RMB|CNY|港币|HKD)?\s*(?P<low>\d+(?:\.\d+)?)"
    r"(?:\s*[-~至–]\s*(?P<high>\d+(?:\.\d+)?))?\s*(?P<scale>[kK千万元]?)"
    r"\s*(?:元)?\s*[/／每]\s*(?P<period>月|天|日|小时|年)", re.I)


def stated_pay(text_db):
    result = {}
    for row in text_db.execute("SELECT job_id,description,requirements FROM job_text"):
        text = (row[1] or "") + "\n" + (row[2] or "")
        match = PAY_LINE.search(text)
        if match:
            factor = {"k":1000, "千":1000, "万":10000}.get(match["scale"].lower(), 1)
            low = float(match["low"])*factor
            high = float(match["high"] or match["low"])*factor
            currency = (match["currency"] or "").upper()
            period = {"月":"monthly","日":"daily","天":"daily","小时":"hourly","年":"yearly"}[match["period"]]
            result[row[0]] = (low, high, currency, period)
    return result


def radar_jobs(conn, pay):
    condition, day = queries.current_job_condition()
    sql = f"""SELECT j.*, c.name as company FROM job j JOIN company c ON j.company_id=c.id
              WHERE {condition} ORDER BY j.last_seen DESC, j.id"""
    seen = set()
    for j in conn.execute(sql, (day,)):
        city = locations(j["cities"])
        if not city or not j["url"].startswith(("https://","http://")):
            continue
        region = "HK" if all(s in ("香港","中国香港","Hong Kong") for s in city.split("、")) else "CN"
        key = (j["company"], j["title"], city, j["url"], j["recruit_type"], j["department"])
        if key in seen:
            continue
        seen.add(key)
        job = Job(region, "job_radar", j["id"], j["title"], j["company"], city,
                  category(j["subcategory"] or j["title"], j["category"] or ""),
                  {"intern":"实习","campus":"校招","social":"社招"}[j["recruit_type"]], j["url"],
                  (j["publish_at"] or "")[:10], (j["apply_end"] or "")[:10], j["last_seen"][:10],
                  j["degree_min"] or "", str(j["grad_year"] or ""))
        if j["id"] in pay:
            job.low, job.high, currency, job.period = pay[j["id"]]
            job.currency = {"人民币":"CNY", "RMB":"CNY", "港币":"HKD"}.get(currency, currency)
            if not job.currency:
                job.currency = "CNY" if region=="CN" else "币种未注明"
        yield job


def job_kind(title, raw_type=""):
    if re.search(r"\bintern(?:ship)?\b|實習|实习", title, re.I) or "intern" in raw_type.lower():
        return "实习"
    if re.search(r"\bgraduate\b|management trainee|應屆|应届|校招|管培", title, re.I):
        return "校招"
    return "社招" if raw_type else "类型待核"


def jobspy_city(raw, region):
    city = str(raw or "").strip()
    hong_kong = re.search(r"hong\s*kong|香港|(?:^|,\s*)hk$", city, re.I)
    if region == "HK":
        if hong_kong:
            return city if "香港" in city else f"香港 · {city}"
        return ""
    if hong_kong or re.search(r"taiwan|maca[ou]|澳门|澳門|臺灣|台湾", city, re.I):
        return ""
    if not re.search(r"\bchina\b|中国|中國", city, re.I) and city.split(",")[0] not in domestic_names():
        return ""
    translations = {"shenzhen":"深圳", "dongguan":"东莞", "guangzhou":"广州", "shanghai":"上海",
                    "beijing":"北京", "hangzhou":"杭州", "chengdu":"成都", "suzhou":"苏州", "wuhan":"武汉",
                    "nanjing":"南京", "xiamen":"厦门", "zhuhai":"珠海", "foshan":"佛山", "tianjin":"天津"}
    first = city.split(",")[0].strip()
    return translations.get(first.casefold(), city)


def jobspy_search(board, term, location, region, *, fetch_description=True):
    country = "Hong Kong" if region == "HK" else "China"
    args = ["--site", board, "--country-indeed", country, "--location", location,
            "--fields", "all", "--hours-old", "336", "-n", "35",
            ]
    if fetch_description:
        args.append("--fetch-description")
    # curl-cffi on Windows cannot always open a CA bundle under a CJK project path.
    with tempfile.TemporaryDirectory() as folder:
        cert = Path(folder) / "ca.pem"
        shutil.copyfile(certifi.where(), cert)
        output, warning = run_tool("jobspy", *([term] if term else []), *args, "--ca-cert", str(cert), timeout=180)
    rows = []
    for line in output.split("\n"):
        if not line.strip():
            continue
        item = json.loads(line)
        city = jobspy_city(item.get("location"), region)
        if not city or not item.get("title") or not item.get("job_url"):
            continue
        title = item["title"]
        job = Job(region, board, str(item.get("id") or item["job_url"]), title,
                  item.get("company") or "未披露", city, category(title, item.get("job_function") or ""),
                  job_kind(title, str(item.get("job_type") or "")), item["job_url"],
                  posted=item.get("date_posted") or "", observed=DAY,
                  low=item.get("min_amount"), high=item.get("max_amount"), currency=item.get("currency") or "",
                  period=item.get("interval") or "", description=item.get("description") or "")
        rows.append(job)
    return rows, warning


def opencli_data(platform, *args):
    program = ROOT/"tools/opencli/node_modules/@jackwener/opencli/dist/src/main.js"
    if not program.is_file():
        raise RuntimeError("OpenCLI 未安装，请在 tools/opencli 运行 npm ci")
    output_flags = [] if platform == "browser" else ["-f", "json"]
    result = subprocess.run(["node", str(program), platform, *args, *output_flags], capture_output=True,
                            encoding="utf8", errors="replace", timeout=75, cwd=ROOT,
                            env={**os.environ, "OPENCLI_WINDOW": "background"},
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        msg = (result.stderr or result.stdout).strip()
        if "EMPTY_RESULT" in msg or ("NO_DATA" in msg and "No jobs matched" in msg):
            return []
        raise RuntimeError(msg[-500:] or f"OpenCLI 退出码 {result.returncode}")
    payload = json.loads(result.stdout)
    return payload.get("data") if isinstance(payload, dict) else payload


def opencli(*args, platform="boss"):
    data = opencli_data(platform, *args)
    if not isinstance(data, list):
        raise ValueError("OpenCLI 返回的岗位列表格式无法识别")
    return data


def boss_batch():
    rows, messages, seen = [], [], set()
    for city, term in (("深圳","实习"), ("深圳","校招"), ("全国","校招"), ("全国","实习"), ("全国","")):
        try:
            items = opencli("search", *([term] if term else []), "--city", city, "--limit", "25")
        except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
            messages.append(f"{DAY} OpenCLI/BOSS {city} {term or '综合'} 查询失败。{exc}")
            continue
        for item in items:
            ref = (item.get("security_id") or "").strip()
            actual_city = (item.get("area") or "").split("·")[0].strip()
            title = item.get("name") or ""
            if ref in seen or not ref or not title or not actual_city or actual_city in ("香港","澳门","台湾"):
                continue
            seen.add(ref)
            job = Job("CN","opencli_boss",ref,title,item.get("company") or "未披露",actual_city,
                      category(title),job_kind(title+" "+(item.get("experience") or "")),item["url"],
                      degree=item.get("degree") or "",observed=DAY)
            salary = (item.get("salary") or "").strip()
            match = re.fullmatch(r"(\d+(?:\.\d+)?)(?:[-~–](\d+(?:\.\d+)?))?(K|元/天|元/小时)(?:[·•]\d+薪)?", salary, re.I)
            if match:
                unit = match[3].lower()
                factor = 1000 if unit == "k" else 1
                job.low, job.high = float(match[1])*factor,float(match[2] or match[1])*factor
                job.currency,job.period = "CNY", {"k":"monthly","元/天":"daily","元/小时":"hourly"}[unit]
            rows.append(job)
        messages.append(f"{DAY} OpenCLI/BOSS {city} {term or '综合'} {len(items)} 条")
    return rows, messages


def frontpage_job(item):
    ref = str(item.get("jobId") or "")
    title, city, url = (str(item.get(key) or "").strip() for key in ("title", "city", "url"))
    if not ref.isdigit() or not title or city not in domestic_names() or city == "香港":
        return None
    if not url.startswith("https://jobs.51job.com/"):
        return None
    job = Job("CN", "opencli_51job", ref, title, item.get("companyFull") or item.get("company") or "未披露",
              city, category(title), job_kind(title + " " + (item.get("workYear") or "")),
              url.split("?", 1)[0], posted=(item.get("issueDate") or "")[:10],
              degree=item.get("degree") or "", observed=DAY)
    salary = (item.get("salary") or "").strip()
    # Interpret the displayed units. The site's numeric fields may be monthly
    # equivalents even when the actual offer is a daily internship stipend.
    match = re.fullmatch(r"(\d+(?:\.\d+)?)([千万元kK]?)(?:[-~–](\d+(?:\.\d+)?)([千万元kK]?))?(?:[/／](天|日|小时|月|年))?(?:[·•]\d+薪)?", salary)
    if match:
        first, unit, second, end_unit, period = match.groups()
        units = {"千":1000, "万":10000, "k":1000, "元":1, "":1}
        low = float(first) * units[(unit or end_unit or "").lower()]
        high = float(second or first) * units[(end_unit or unit or "").lower()]
        if high >= low and (period or (end_unit or unit) in ("千", "万", "K", "k")):
            job.low, job.high = low, high
            job.currency = "CNY"
            job.period = {"天":"daily", "日":"daily", "小时":"hourly", "年":"yearly"}.get(period, "monthly")
    return job


CAMPUS_BOARDS = {
    "zhaopin": ("智联招聘", ".job-detail-panel a[href*='/jobdetail/']", r"https://www\.zhaopin\.com/jobdetail/([A-Za-z0-9_-]+)\.html?"),
    "liepin": ("猎聘", 'a[data-nick="job-detail-job-info"]', r"https://www\.liepin\.com/((?:job|a)/\d+)\.shtml"),
    "nowcoder": ("牛客", ".job-card-item", r"https://www\.nowcoder\.com/jobs/detail/(\d+)"),
    "shixiseng": ("实习僧", ".intern-detail__job a.title", r"https://www\.shixiseng\.com/intern/(inn_[a-zA-Z0-9]+)"),
}


def campus_url(board, area, kind):
    local = area == "深圳"
    if board == "zhaopin":
        return f"https://www.zhaopin.com/sou?jl={765 if local else 489}&kw={quote(kind)}"
    if board == "liepin":
        slug = "zpshixisheng" if kind == "实习" else "zpyingjiesheng"
        return "https://www.liepin.com/" + ("city-sz/" if local else "") + slug + "/"
    if board == "nowcoder":
        path = "intern/center" if kind == "实习" else "school/jobs"
        return "https://www.nowcoder.com/jobs/" + path + ("?city=" + quote(area) if local else "")
    return ("https://www.shixiseng.com/interns/?type=" + ("intern" if kind == "实习" else "school")
            + "&city=" + quote(area) + ("&keyword=" + quote("深圳") if local else ""))


@lru_cache
def city_aliases():
    # District names can refer to more than one city, e.g. 鼓楼区.
    with distribution("cpca").locate_file("cpca/resources/adcodes.csv").open(encoding="utf-8-sig") as f:
        areas = {r["adcode"][:6]: r["name"] for r in csv.DictReader(f)}
    cities, districts = {}, {}
    for code, name in areas.items():
        if code[:2] in ("71","81","82"):
            continue
        if code.endswith("0000") and code[:2] in ("11","12","31","50"):
            cities[name] = name.removesuffix("市")
        elif code.endswith("00") and not code.endswith("0000") and name not in ("市辖区","县") and "直辖" not in name:
            cities[name] = name.removesuffix("市")
    for code, name in areas.items():
        if code.endswith("00"):
            continue
        parent = areas.get(code[:4] + "00")
        city = cities.get(parent) or cities.get(areas.get(code[:2] + "0000"))
        if city:
            districts.setdefault(name, set()).add(city)
        elif name.endswith("市") and code[:2] not in ("71","81","82"):
            cities[name] = name[:-1]
    return {**cities, **{c:c for c in cities.values()}}, districts


def campus_city(location, area):
    cities, districts = city_aliases()
    parts = re.split(r"[·\s|\-]+", location.strip())
    name = parts[0]
    city = cities.get(name)
    if not city:
        options = districts.get(name, set())
        if len(options) == 1:
            city = next(iter(options))
        elif area == "深圳" and area in options:
            city = area
        elif name == "全国":
            city = name
    return city if area == "全国" or city == area else None


def campus_jobs(board):
    label, selector, url_pattern = CAMPUS_BOARDS[board]
    session = ("--session", board + "-" + uuid4().hex[:10], "--window", "background")
    file = "zhaopin_cards.js" if board == "zhaopin" else "campus_cards.js"
    script = (ROOT / "tools" / file).read_text(encoding="utf-8")
    jobs, notes = {}, []
    errors = (RuntimeError, ValueError, OSError, subprocess.TimeoutExpired)
    try:
        for area in ("深圳", "全国"):
            for kind in ("实习", "校招"):
                query = f"{DAY} OpenCLI/{label} {area} {kind}"
                try:
                    opencli_data("browser", *session, "open", campus_url(board, area, kind))
                    opencli_data("browser", *session, "wait", "selector", selector)
                    cards = json.loads(opencli_data("browser", *session, "eval", script))
                    if not cards:
                        raise ValueError("未取得职位卡片与对应原文")
                    accepted = 0
                    for card in cards:
                        match = re.fullmatch(url_pattern, card.get("url") or "")
                        title, company = card.get("title"), card.get("company")
                        locations = card.get("fields") or [card.get("city") or ""]
                        city = next((c for loc in locations if (c := campus_city(loc, area))), None)
                        if not (match and title and company and city) or re.search(r"[\ue000-\uf8ff]", title + company):
                            continue
                        tags = card.get("tags") or ""
                        if board == "shixiseng" and ((kind == "实习") != ("天/周" in tags)):
                            continue
                        detected = job_kind(title + " " + tags)
                        if detected == "类型待核" and re.search(r"校园招聘|春招|秋招|(?:20)?\d{2}届", title):
                            detected = "校招"
                        if detected == "类型待核":
                            if board in ("zhaopin", "liepin"):
                                continue
                            detected = kind
                        degree = re.search(r"博士|硕士|本科|大专|中专", tags)
                        job = Job("CN", "opencli_" + board, match[1], title, company, city,
                                  category(title), detected, card["url"], observed=DAY,
                                  degree=degree[0] if degree else "")
                        salary = re.fullmatch(r"(\d+(?:\.\d+)?)(?:-(\d+(?:\.\d+)?))?(K(?:/月)?|元/天|/天)(?:·\d+薪)?",card.get("salary") or "",re.I)
                        if salary:
                            monthly = salary[3].lower().startswith("k")
                            factor = 1000 if monthly else 1
                            job.low, job.high = float(salary[1])*factor, float(salary[2] or salary[1])*factor
                            job.currency, job.period = "CNY", "monthly" if monthly else "daily"
                        jobs.setdefault(job.ref, job)
                        accepted += 1
                    notes.append(f"{query} 读取 {len(cards)} 条，核实 {accepted} 条")
                except errors as exc:
                    notes.append(f"{query} 查询失败。{exc}")
    finally:
        try:
            opencli_data("browser", *session, "close")
        except errors as exc:
            notes.append(f"{label}标签关闭失败。{exc}")
    return list(jobs.values()), notes


def opencli_batch():
    rows, messages = boss_batch()
    seen = set()
    for city in ("深圳", "全国"):
        for term in ("实习", "校招"):
            for page in (1, 2):
                label = f"{DAY} OpenCLI/前程无忧 {city} {term} 第{page}页"
                try:
                    items = opencli("search", term, "--area", city, "--sort", "最新",
                                    "--page", str(page), "--limit", "50", platform="51job")
                except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
                    messages.append(f"{label} 查询失败。{exc}")
                    break
                for item in items:
                    job = frontpage_job(item)
                    if job and job.ref not in seen:
                        rows.append(job)
                        seen.add(job.ref)
                messages.append(f"{label} {len(items)} 条")
                if len(items) < 50:
                    break
    for board in CAMPUS_BOARDS:
        jobs, notes = campus_jobs(board)
        rows.extend(jobs)
        messages.extend(notes)
    return rows, messages


def linkedin_batch(searches):
    pending = deque((region, city, term, False) for region, city, term in searches)
    jobs, notes = {}, []
    next_request = 0
    while pending:
        region, city, term, retry = pending.popleft()
        wait = next_request - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        label = f"{DAY} JobSpy/linkedin {city} {term or '综合'}" + (" 延迟补搜" if retry else "")
        try:
            rows, diagnostic = jobspy_search("linkedin", term, city, region, fetch_description=not retry)
            for job in rows:
                key = (region, job.ref)
                if key not in jobs or job.description:
                    jobs[key] = job
            notes.append(f"{label} {len(rows)} 条")
        except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
            diagnostic = str(exc)
            notes.append(f"{label} 查询失败")
        if re.search(r"(?:status(?: code)?[ :=]+429\b|too many requests)", diagnostic, re.I):
            delay = 60
            hint = re.search(r"retry-after\s*[:=]\s*(\d+)", diagnostic, re.I)
            if hint:
                delay = max(delay, int(hint[1]))
            next_request = time.monotonic() + delay
            notes[-1] += f"（LinkedIn 返回 429，后续请求至少间隔 {delay} 秒）"
            if region == "HK" and not retry:
                pending.append((region, city, term, True))
        elif diagnostic:
            notes[-1] += f"（{diagnostic[-150:]}）"
    return list(jobs.values()), notes


def discover_jobs():
    searches = [("CN",city,term,("indeed",)) for city in ("Shenzhen, China","China")
                for term in ("intern","graduate","")]
    searches.extend(("HK","Hong Kong",term,("seek","indeed")) for term in ("intern","graduate",""))
    linkedin_searches = [(region, city, term) for region, city, term, _ in searches]

    def query(spec):
        region, location, term, boards = spec
        jobs, messages = [], []
        for board in boards:
            label = f"{DAY} JobSpy/{board} {location} {term or '综合'}"
            try:
                rows, warning = jobspy_search(board,term,location,region)
                jobs.extend(rows)
                messages.append(f"{label} {len(rows)} 条" + (f"（{warning[-150:]}）" if warning else ""))
            except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
                messages.append(f"{label} 查询失败，{exc}")
        return jobs,messages

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(opencli_batch), pool.submit(linkedin_batch, linkedin_searches),
                   *(pool.submit(query,spec) for spec in searches)]
        all_jobs, notes = [], []
        for future in futures:
            batch, messages = future.result()
            all_jobs.extend(batch)
            notes.extend(messages)
    return all_jobs, notes
