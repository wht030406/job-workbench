"""Collect campus recruitment cards through the OpenCLI browser."""
import json
import re
import subprocess
from urllib.parse import quote
from uuid import uuid4

from .geography import campus_city
from .model import Job, category, job_kind
from .opencli import opencli_data
from .runtime import DAY, ROOT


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
