"""Resolve a catalogue ID to the job text and its original listings."""
import sqlite3
import subprocess
from contextlib import closing

from jobradar import local
from jobradar.core import queries

from .opencli import opencli
from .query import display
from .storage import connect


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
