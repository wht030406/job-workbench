"""Update upstream snapshots and merge provider results into the catalogue."""
import hashlib
import json
import sqlite3
import subprocess

import requests
from jobradar import local

from src.catalog import company_sizes

from .discovery import discover_jobs
from .radar import radar_jobs, stated_pay
from .runtime import ROOT, run_tool
from .storage import apply_visibility, save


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


def update_radar():
    try:
        run_tool("jobradar","update","--plain-text","--no-index","--keep","2",timeout=1800)
    except RuntimeError as exc:
        if "无法核实远端完整性清单" not in str(exc):
            raise
        run_tool("python","-X","utf8",str(ROOT/"scripts/radar_release.py"),timeout=1800)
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
