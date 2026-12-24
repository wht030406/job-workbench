"""Invoke OpenCLI and normalize BOSS and 51job results."""
import json
import os
import re
import subprocess

from .geography import domestic_names
from .model import Job, category, job_kind
from .runtime import DAY, ROOT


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
