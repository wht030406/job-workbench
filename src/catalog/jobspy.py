"""Run JobSpy searches and handle LinkedIn retries."""
import json
import re
import shutil
import subprocess
import tempfile
import time
from collections import deque
from pathlib import Path

import certifi

from .geography import jobspy_city
from .model import Job, category, job_kind
from .runtime import DAY, run_tool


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
