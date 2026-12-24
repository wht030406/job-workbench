"""Schedule provider searches, preserving diagnostics for each query."""
import subprocess
from concurrent.futures import ThreadPoolExecutor

from .campus import CAMPUS_BOARDS, campus_jobs
from .jobspy import jobspy_search, linkedin_batch
from .opencli import boss_batch, frontpage_job, opencli
from .runtime import DAY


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
