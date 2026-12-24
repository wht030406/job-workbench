"""Composition root and Windows entry point for the local workbench."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import os
import secrets
import sys

from src.catalog.runtime import DATA, ROOT
from src.catalog.storage import connect as connect_jobs
from src.assistant.form_session import Assistant
from src.application import workbench_tasks as tasks
from config.workbench_address import PORT
from src.tracking import eligibility, scheduler, reminders, progress, mail_sync, timeline
from src.api import tracking, assist, batch, profile, queue, revisions, storage, templates, worker
from src.api import catalogue as job_views
from src.api.http import create_app
from src.api.storage import BUSY, CODES
from src.api.revisions import editable_fields
from src.api.templates import default_template


TOKEN = secrets.token_urlsafe(32)
MAIL = {}
pool = ThreadPoolExecutor(max_workers=1,thread_name_prefix="applications")
assistant = Assistant()
STATE = DATA/"workbench.sqlite"
FACETS = (None,None)


def state():
    return storage.state(STATE)


def catalogue():
    return storage.catalogue(DATA)


def candidate_offset():
    with state() as db:
        return eligibility.profile(db)["utc_offset"]


def init():
    storage.init(DATA, state)
    with closing(catalogue()) as cat, state() as db:
        eligibility.seed_attempts(db, tasks.OUTPUT/"投递归档")
        reminders.sync_deadlines(db, cat, eligibility.profile(db)["utc_offset"])
        reminders.generate(db)
        scheduler.schedule(db, "deadline-scan", "deadline", interval_seconds=3600,
                            due_at=timeline.utcnow())
        scheduler.schedule(db, "mail-scan", "mail", interval_seconds=300,
                            due_at=timeline.utcnow())
        for item in db.execute("SELECT code,status,stamp FROM items").fetchall():
            progress.plan(db, item["code"], item["status"],
                          stale_days=progress.staleness_days(item["stamp"]))


def update(code, **changes):
    storage.update(state, code, **changes)


def get_job(code, *, fetch_missing=True):
    return job_views.get_job(catalogue, code, fetch_missing=fetch_missing)


def get_metadata():
    global FACETS
    FACETS = job_views.metadata(DATA, catalogue, FACETS)
    return FACETS[1]


def execute_one(code, action, template=None):
    worker.execute_one(code, action, template, state=state, update=update,
                       get_job=get_job, mail_settings=MAIL)


def build_app():
    # Resolve the job at request time, including on the Playwright worker.
    def lookup(code, **options):
        return get_job(code, **options)

    return create_app(ROOT / "ui", TOKEN, [
        job_views.blueprint(catalogue, lookup, get_metadata, TOKEN, state),
        tracking.blueprint(state, catalogue, lookup, tracked_items, lambda code: progress_job(code)),
        queue.blueprint(state, catalogue, assistant),
        assist.blueprint(state, lookup, assistant),
        templates.blueprint(state, assistant),
        revisions.blueprint(state, lookup, assistant, ROOT),
        batch.blueprint(state, assistant, pool, execute_one),
        profile.blueprint(MAIL),
    ])


scheduler.register("deadline",reminders.make_handler(lambda:STATE,lambda:DATA/"jobs.sqlite",candidate_offset))


def tracked_items():
    with state() as db, closing(catalogue()) as cat:
        rows=[dict(r) for r in db.execute("SELECT code,receipt FROM items")]
        companies={r["code"]:r["company"] for r in cat.execute("SELECT code,company FROM jobs")}
        for row in rows:
            row["company"]=companies.get(row["code"],"")
        return rows


scheduler.register("mail",mail_sync.make_handler(lambda:STATE,tracked_items))


def progress_job(code):
    with closing(catalogue()) as cat, state() as db:
        j=cat.execute("SELECT title,company,url FROM jobs WHERE code=?",(code,)).fetchone()
        item=db.execute("SELECT target_url FROM items WHERE code=?",(code,)).fetchone()
    if not j:
        return None
    return dict(title=j["title"],company=j["company"],url=j["url"],
                target_url=item["target_url"] if item else "")


scheduler.register("progress",progress.make_handler(lambda:STATE,progress_job))


app = build_app()


def main():
    DATA.mkdir(exist_ok=True)
    if os.name == "nt":
        import msvcrt
        # Keep this handle open for the lifetime of the server.
        instance = (DATA / "workbench.lock").open("a+b")
        try:
            msvcrt.locking(instance.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            sys.exit("Workbench already running or lock unavailable")
    from waitress import create_server
    server=create_server(app,host="127.0.0.1",port=PORT,threads=6)
    init()
    dispatcher=scheduler.Dispatcher(lambda:STATE,logger=app.logger)
    dispatcher.start()
    try:
        server.run()
    finally:
        dispatcher.stop()


if __name__ == "__main__":
    main()
