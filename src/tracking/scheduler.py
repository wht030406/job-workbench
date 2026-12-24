"""Local tick dispatcher for the workbench. Phase 0 makes no network calls.

Later phases only register a handler for a watch_tasks.kind and insert task
rows; the claim/lease/backoff lifecycle below stays unchanged. The dispatcher
runs in one daemon thread and must be started explicitly (never at import), so
tests and the acceptance server can load the app without a live loop.
"""
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
import logging
import sqlite3
import threading

from src.tracking.timeline import utcnow

DEFAULT_INTERVAL = 30
LEASE_SECONDS = 120
MAX_BACKOFF = 3600
CLAIM_LIMIT = 20

HANDLERS = {}


def register(kind, handler):
    HANDLERS[kind] = handler


def unregister(kind):
    HANDLERS.pop(kind, None)


def _housekeep(task):
    """Local-only smoke-test handler; expired leases are cleared by the tick itself."""
    return "ok"


register("housekeep", _housekeep)


def create_tables(db):
    db.execute("""CREATE TABLE IF NOT EXISTS watch_tasks(
                   key TEXT PRIMARY KEY, code TEXT, kind TEXT NOT NULL,
                   enabled INTEGER DEFAULT 1, next_check_at TEXT,
                   interval_seconds INTEGER, failures INTEGER DEFAULT 0,
                   last_checked_at TEXT, last_status TEXT, lease_until TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS watch_tasks_due ON watch_tasks(enabled,next_check_at)")


def schedule(db, key, kind, *, code=None, interval_seconds=None, due_at=None, clock=utcnow):
    """Insert or refresh a polling plan without resetting failure counters."""
    db.execute("""INSERT INTO watch_tasks(key,code,kind,enabled,interval_seconds,next_check_at)
                  VALUES(?,?,?,1,?,?) ON CONFLICT(key) DO UPDATE SET
                  code=excluded.code,kind=excluded.kind,enabled=1,
                  interval_seconds=excluded.interval_seconds,next_check_at=excluded.next_check_at""",
               (key, code, kind, interval_seconds or DEFAULT_INTERVAL, due_at or clock()))


def expire_leases(db, now):
    db.execute("UPDATE watch_tasks SET lease_until=NULL WHERE lease_until IS NOT NULL AND lease_until<=?", (now,))


class Dispatcher:
    def __init__(self, state_path, *, interval=DEFAULT_INTERVAL, clock=utcnow, logger=None):
        self.state_path = state_path
        self.interval = interval
        self.clock = clock
        self.log = logger or logging.getLogger("workbench.scheduler")
        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()

    def plus(self, seconds):
        return (datetime.fromisoformat(self.clock()) + timedelta(seconds=seconds)).isoformat(timespec="seconds")

    @contextmanager
    def connection(self):
        path = self.state_path() if callable(self.state_path) else self.state_path
        with closing(sqlite3.connect(str(path), timeout=30)) as db:
            db.row_factory = sqlite3.Row
            with db:
                yield db

    def tick(self):
        now = self.clock()
        lease = self.plus(LEASE_SECONDS)
        with self.connection() as db:
            expire_leases(db, now)
            due = db.execute("""SELECT key,code,kind,interval_seconds,failures FROM watch_tasks
                WHERE enabled=1 AND next_check_at IS NOT NULL AND next_check_at<=?
                AND (lease_until IS NULL OR lease_until<=?)
                ORDER BY next_check_at,key LIMIT ?""", (now, now, CLAIM_LIMIT)).fetchall()
            for task in due:
                db.execute("UPDATE watch_tasks SET lease_until=?,last_checked_at=? WHERE key=?",
                           (lease, now, task["key"]))
        for task in due:
            self._run({key: task[key] for key in task.keys()})

    def _run(self, task):
        key, kind = task["key"], task["kind"]
        failures, status = 0, "ok"
        try:
            handler = HANDLERS.get(kind)
            result = handler(task) if handler else "no-handler"
            status = str(result or "ok")[:200]
        except Exception:
            self.log.exception("watch task %s failed", key)
            failures = task["failures"] + 1
            status = "error"
        delay = task["interval_seconds"] or self.interval
        if failures:
            delay = min(delay * 2 ** min(failures - 1, 6), MAX_BACKOFF)
        with self.connection() as db:
            db.execute("""UPDATE watch_tasks SET lease_until=NULL,last_status=?,failures=?,
                          next_check_at=? WHERE key=?""", (status, failures, self.plus(delay), key))

    def _loop(self):
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                self.log.exception("dispatcher tick failed")
            if self._stop.wait(self.interval):
                break

    def start(self):
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = threading.Thread(target=self._loop, name="workbench-dispatcher", daemon=True)
            self._thread.start()

    def stop(self, timeout=5):
        self._stop.set()
        with self._lock:
            thread, self._thread = self._thread, None
        if thread and thread is not threading.current_thread():
            thread.join(timeout)
