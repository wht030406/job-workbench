"""Selection, queue status, bulk removal and manual receipt reconciliation."""
from contextlib import closing
from datetime import datetime
from pathlib import Path
from statistics import median

from flask import Blueprint, abort, jsonify, request

from src.tracking import progress, timeline
from src.tracking.progress import RECORD_STATUSES
from .storage import BUSY, CODES


def blueprint(state, catalogue, assistant):
    bp = Blueprint("queue", __name__)

    @bp.get("/api/queue")
    def queue():
        with state() as db, closing(catalogue()) as cat:
            result=[]
            durations=[r[0] for r in db.execute("SELECT generation_seconds,folder FROM items WHERE generation_seconds>0 ORDER BY stamp DESC LIMIT 30")
                       if (Path(r[1])/"用时.json").is_file()]
            for r in db.execute(f"SELECT * FROM items WHERE selected=1 OR status IN ({','.join('?' for _ in RECORD_STATUSES)}) ORDER BY stamp DESC,code", RECORD_STATUSES):
                job=cat.execute("SELECT title,company,url FROM jobs WHERE code=?",(r["code"],)).fetchone()
                if job:
                    item=dict(r)
                    item["pages"]=len(list((Path(item["folder"])/"pages").glob("page-*.png"))) if item["version"] else 0
                    item.pop("folder")
                    result.append({**item,**dict(job)})
        return jsonify(rows=result, typical_seconds=round(median(durations)) if durations else None,
                       assisting=assistant.code)


    @bp.post("/api/select")
    def select():
        body=request.get_json()
        code=body["code"]
        with closing(catalogue()) as db:
            if not db.execute("SELECT 1 FROM jobs WHERE code=?",(code,)).fetchone():
                abort(404)
        with state() as db:
            db.execute("BEGIN IMMEDIATE")
            if code==assistant.code and not body["selected"]:
                abort(409,description="请先结束该岗位的智能填表。")
            db.execute("INSERT INTO items(code,selected) VALUES(?,?) ON CONFLICT(code) DO UPDATE SET selected=excluded.selected",
                       (code,int(bool(body["selected"]))))
        return jsonify(ok=True)


    @bp.post("/api/queue/resolve")
    def resolve_submission():
        """Record an explicit local check. This endpoint never queues a submission."""
        body=request.get_json()
        if (not isinstance(body,dict) or not isinstance(body.get("code"),str)
                or not CODES.fullmatch(body["code"]) or not isinstance(body.get("attempt"),str)
                or not body["attempt"] or body.get("result") not in ("sent","not_sent")):
            abort(400, description="请先核实本次投递结果。")
        with state() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT * FROM items WHERE code=? AND status='待核实' AND attempt=?",
                           (body["code"],body["attempt"])).fetchone()
            if not row:
                abort(409,description="投递状态已经变化，请刷新后再核实。")
            confirmed=body["result"]=="sent"
            if confirmed:
                status="邮件已发送" if row["channel"]=="招聘邮箱" else "已提交"
                note="已人工核实投递成功。"
            else:
                status="可预览" if row["version"] and row["resume_engine"]=="Resume Matcher" else "已选"
                note="已人工核实未提交。重新投递前请核对简历与渠道。"
            now=datetime.now().isoformat(timespec="seconds")
            db.execute("INSERT INTO submission_checks VALUES (?,?,?,?,?,?)",
                       (row["attempt"],row["code"],row["version"],row["note"],body["result"],now))
            db.execute("UPDATE items SET status=?, note=?, stamp=?, selected=? WHERE code=?",
                       (status,note,now,row["selected"] if confirmed else 1,row["code"]))
            timeline.record_transition(db, row["code"], row["status"], status, reason=note)
            progress.plan(db, row["code"], status)
        return jsonify(status=status)


    @bp.post("/api/queue/clear")
    def clear_queue():
        body = request.get_json()
        codes = body.get("codes") if isinstance(body, dict) else None
        if not isinstance(codes, list) or not all(isinstance(c, str) and CODES.fullmatch(c) for c in codes):
            abort(400, description="岗位列表无效，请刷新后重试。")
        # Only deselect the confirmed rows. Recheck status inside the same transaction
        # so a concurrent submission or generation takes precedence.
        with state() as db:
            db.execute("BEGIN IMMEDIATE")
            protected = ",".join("?" for _ in BUSY)
            changed = db.executemany(
                f"UPDATE items SET selected=0 WHERE code=? AND selected=1 AND status NOT IN ({protected})",
                ((code, *BUSY) for code in set(codes) if code!=assistant.code),
            )
            removed = changed.rowcount
        return jsonify(removed=removed)

    return bp
