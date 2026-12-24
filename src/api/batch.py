"""Claim jobs in one transaction, then dispatch the eligible tasks."""
from datetime import datetime

from flask import Blueprint, abort, jsonify, request

from src.tracking import timeline
from src.resume import resume_styles as styles
from .storage import BUSY
from .templates import default_template


def blueprint(state, assistant, pool, execute_one):
    bp = Blueprint("batch", __name__)

    @bp.post("/api/batch/<action>")
    def batch(action):
        if action not in ("generate","regenerate","submit"):
            abort(404)
        requested=request.get_json()["items"]
        if action=="regenerate" and len(requested)!=1:
            abort(400)
        queued=[]
        with state() as db:
            db.execute("BEGIN IMMEDIATE")
            template=styles.validate_style(request.get_json().get("template",default_template(db))) if action=="generate" else None
            for code,version in requested.items():
                row=db.execute("SELECT * FROM items WHERE code=? AND selected=1",(code,)).fetchone()
                if not row or row["status"] in BUSY or assistant.code==code:
                    continue
                if action=="submit" and (not version or row["version"]!=version or
                        row["resume_engine"]!="Resume Matcher" or row["channel"] not in ("北森网申","招聘邮箱")
                        or row["status"] not in ("可预览","需处理")):
                    continue
                if action in ("generate","regenerate"):
                    if action=="regenerate":
                        if not version or version!=row["version"] or row["status"]!="可预览":
                            continue
                        template=row["template_id"]
                        if not template or template=="uploaded-pdf":
                            template=default_template(db)
                    elif row["version"] and row["status"]=="可预览":
                        continue
                    db.execute("""UPDATE items SET status='生成中',note='已排队，等待生成',generation_percent=0,
                               generation_started=0,stamp=? WHERE code=?""",
                               (datetime.now().isoformat(timespec="seconds"),code))
                else:
                    db.execute("""UPDATE items SET status='投递中',note='正在准备投递',
                                  attempt=lower(hex(randomblob(16))), submit_phase='preparing', stamp=? WHERE code=?""",
                               (datetime.now().isoformat(timespec="seconds"),code))
                timeline.record_transition(db, code, row["status"], "投递中" if action=="submit" else "生成中",
                                           reason="已排队，等待投递" if action=="submit" else "已排队，等待生成")
                queued.append(code)
        for code in queued:
            pool.submit(execute_one,code,action,template)
        return jsonify(queued=len(queued))

    return bp
