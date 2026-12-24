"""SQLite connections, schema migrations and interrupted task recovery."""
from contextlib import closing, contextmanager
from datetime import datetime
import re
import sqlite3

from src.tracking import progress, timeline, scheduler, eligibility, reminders
from src.catalog import company_sizes
from src.catalog.storage import connect as connect_jobs


CODES = re.compile(r"(CN|HK)-[A-F0-9]{14}")
BUSY = ("生成中", *progress.RECORD_STATUSES)


@contextmanager
def state(path):
    with closing(sqlite3.connect(path,timeout=30)) as db:
        db.row_factory=sqlite3.Row
        with db:
            yield db


def catalogue(data):
    db=sqlite3.connect((data/"jobs.sqlite").as_uri()+"?mode=ro",uri=True,timeout=30)
    db.row_factory=sqlite3.Row
    return db


def init(data, state):
    if not (data/"jobs.sqlite").exists():
        with closing(connect_jobs(data)):
            pass
    with closing(sqlite3.connect(data/"jobs.sqlite")) as db:
        company_sizes.create_table(db)
    with state() as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("""CREATE TABLE IF NOT EXISTS items(code TEXT PRIMARY KEY, selected INTEGER DEFAULT 1,
                   status TEXT DEFAULT '已选', note TEXT DEFAULT '', folder TEXT DEFAULT '', version TEXT DEFAULT '',
                   channel TEXT DEFAULT '', recipient TEXT DEFAULT '', subject TEXT DEFAULT '', stamp TEXT DEFAULT '',
                   receipt TEXT DEFAULT '')""")
        if "target_url" not in {r[1] for r in db.execute("PRAGMA table_info(items)")}:
            db.execute("ALTER TABLE items ADD COLUMN target_url TEXT DEFAULT ''")
        if "resume_engine" not in {r[1] for r in db.execute("PRAGMA table_info(items)")}:
            db.execute("ALTER TABLE items ADD COLUMN resume_engine TEXT DEFAULT ''")
            db.execute("""UPDATE items SET status='旧稿待重做',note='上轮审核稿，可查看。重新生成将使用 Resume Matcher。'
                          WHERE version!='' AND status IN ('可预览','需处理','待生成')""")
        if "template_id" not in {r[1] for r in db.execute("PRAGMA table_info(items)")}:
            db.execute("ALTER TABLE items ADD COLUMN template_id TEXT DEFAULT ''")
        for column in ("generation_started", "generation_percent", "generation_seconds"):
            if column not in {r[1] for r in db.execute("PRAGMA table_info(items)")}:
                db.execute(f"ALTER TABLE items ADD COLUMN {column} INTEGER DEFAULT 0")
        db.execute("CREATE TABLE IF NOT EXISTS preferences(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        if "attempt" not in {r[1] for r in db.execute("PRAGMA table_info(items)")}:
            db.execute("ALTER TABLE items ADD COLUMN attempt TEXT DEFAULT ''")
        if "submit_phase" not in {r[1] for r in db.execute("PRAGMA table_info(items)")}:
            db.execute("ALTER TABLE items ADD COLUMN submit_phase TEXT DEFAULT ''")
        db.execute("UPDATE items SET attempt=lower(hex(randomblob(16))) WHERE status IN ('投递中','待核实') AND attempt=''")
        db.execute("""CREATE TABLE IF NOT EXISTS submission_checks(
                   attempt TEXT PRIMARY KEY, code TEXT, version TEXT, previous_note TEXT,
                   resolution TEXT, checked_at TEXT)""")
        timeline.migrate(db)
        scheduler.create_tables(db)
        scheduler.expire_leases(db, timeline.utcnow())
        eligibility.create_tables(db)
        reminders.create_tables(db)
        interrupted = db.execute("SELECT code,status FROM items WHERE status IN ('投递中','生成中')").fetchall()
        db.execute("""UPDATE items SET status='需处理',note='工作台在提交前中断，请核对后再试。'
                      WHERE status='投递中' AND submit_phase='preparing'""")
        db.execute("UPDATE items SET status='待核实',note='服务在提交期间中断，请核实官网或邮件记录。' WHERE status='投递中'")
        db.execute("UPDATE items SET status='可预览',note='更新中断，已保留上一版。' WHERE status='生成中' AND version!='' AND resume_engine='Resume Matcher'")
        db.execute("UPDATE items SET status='待生成',note='服务已重新启动，可重新生成。' WHERE status='生成中'")
        for row in interrupted:
            after = db.execute("SELECT status FROM items WHERE code=?", (row["code"],)).fetchone()[0]
            timeline.record_transition(db, row["code"], row["status"], after, reason="服务启动时修复中断状态")


def update(state, code,**changes):
    changes["stamp"]=datetime.now().isoformat(timespec="seconds")
    with state() as db:
        before=db.execute("SELECT status FROM items WHERE code=?",(code,)).fetchone()
        db.execute("UPDATE items SET "+",".join(k+"=?" for k in changes)+" WHERE code=?",[*changes.values(),code])
        if "status" in changes and before:
            timeline.record_transition(db,code,before["status"],changes["status"])
