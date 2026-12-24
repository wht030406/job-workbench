"""Employer headcounts from public company profiles and issuer disclosures."""
from collections import defaultdict
from datetime import date, timedelta
from urllib.parse import urlencode

import requests

LABELS = ("大厂", "中厂", "小厂", "规模未知")
RULE = "按披露的员工人数分档：大厂 1,000 人及以上，中厂 100–999 人，小厂 1–99 人。"
API = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
REPORT = "RPT_F10_ORG_BASICINFO"
# Exact recruiting names. A group disclosure only applies to the named group.
DISCLOSURES = [
    ("腾讯", 115849, "腾讯集团，2025 年末", "https://static.www.tencent.com/uploads/2026/03/18/f78591955e05a6db4e31e128bdaefefa.pdf"),
    ("字节跳动", 150000, "字节跳动全球员工超过 15 万人，官网简介（下限）", "https://www.bytedance.com/security_doors"),
    ("Cinda International Holdings Limited", 78, "信达国际控股集团，2025 年末", "https://www1.hkexnews.hk/listedco/listconews/sehk/2026/0420/2026042000364.pdf"),
]


def band(count):
    if count >= 1000:
        return LABELS[0]
    if count >= 100:
        return LABELS[1]
    return LABELS[2]


def create_table(db):
    db.execute("""CREATE TABLE IF NOT EXISTS company_sizes (
        employer TEXT PRIMARY KEY COLLATE NOCASE, employees INTEGER NOT NULL,
        size TEXT NOT NULL, scope TEXT NOT NULL, evidence TEXT NOT NULL, checked TEXT NOT NULL)""")


def collect():
    profiles = defaultdict(dict)
    page = 1
    with requests.Session() as session:
        while True:
            params = dict(reportName=REPORT, columns="SECUCODE,ORG_NAME,ORG_NAME_EN,SECURITY_NAME_ABBR,TOTAL_NUM",
                          sortColumns="SECUCODE", sortTypes="1", pageSize=500, pageNumber=page, source="HSF10", client="PC")
            response = session.get(API, params=params, timeout=(5,20))
            response.raise_for_status()
            payload = response.json()
            if not payload.get("success") or not payload.get("result", {}).get("data"):
                raise ValueError("公司资料返回不完整")
            result = payload["result"]
            for row in result["data"]:
                org, count = row["ORG_NAME"], row["TOTAL_NUM"]
                if not org or not isinstance(count,int) or count<=0:
                    continue
                for name in (org,row["ORG_NAME_EN"],row["SECURITY_NAME_ABBR"]):
                    if name and len(name.strip())>=2:
                        profiles[name.strip().casefold()][org,count] = (name.strip(),row["SECUCODE"])
            if page>=result["pages"]:
                break
            page+=1
    records=[]
    for matches in profiles.values():
        if len(matches)!=1:
            continue
        ((org,count),(name,symbol)), = matches.items()
        ref = API+"?"+urlencode(dict(reportName=REPORT, columns="ORG_NAME,TOTAL_NUM",
                                   filter=f'(SECUCODE="{symbol}")',source="HSF10",client="PC"))
        records.append((name,count,org+" · 东方财富公司资料",ref))
    return records


def refresh(db):
    create_table(db)
    checked=db.execute("SELECT value FROM metadata WHERE key='size_updated'").fetchone()
    today=date.today()
    if checked and checked[0] >= (today-timedelta(days=30)).isoformat():
        return
    records=collect()
    with db:
        db.execute("DELETE FROM company_sizes")
        db.executemany("INSERT OR REPLACE INTO company_sizes VALUES(?,?,?,?,?,?)",
                       ((name,n,band(n),scope,url,today.isoformat()) for name,n,scope,url in records+DISCLOSURES))
        db.execute("INSERT OR REPLACE INTO metadata VALUES('size_updated',?)",(today.isoformat(),))
