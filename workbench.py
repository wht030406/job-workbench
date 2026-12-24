"""Composition root and Windows entry point for the local workbench."""
from concurrent.futures import ThreadPoolExecutor
import os
import secrets
import sys

from src.catalog.runtime import DATA, ROOT
from src.catalog.storage import connect as connect_jobs
from src.assistant.form_session import Assistant
from src.application import workbench_tasks as tasks
from config.workbench_address import PORT
from src.api import assist, batch, profile, queue, revisions, storage, templates, worker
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


def init():
    storage.init(DATA, state)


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
        job_views.blueprint(catalogue, lookup, get_metadata, TOKEN),
        queue.blueprint(state, catalogue, assistant),
        assist.blueprint(state, lookup, assistant),
        templates.blueprint(state, assistant),
        revisions.blueprint(state, lookup, assistant, ROOT),
        batch.blueprint(state, assistant, pool, execute_one),
        profile.blueprint(MAIL),
    ])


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
    server.run()


if __name__ == "__main__":
    main()
