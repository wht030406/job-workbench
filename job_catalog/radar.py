"""Read and normalize the published job_radar snapshot and text records."""
import re

from jobradar.core import queries

from .geography import locations
from .model import Job, category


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
