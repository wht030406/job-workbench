"""Load the reviewed job version on the dedicated browser worker."""
from datetime import date

from flask import Blueprint, abort, jsonify, request

from .storage import CODES


def blueprint(state, get_job, assistant):
    bp = Blueprint("assist", __name__)

    def load_assist_job(body):
        code=body.get("code")
        if not isinstance(code,str) or not CODES.fullmatch(code):
            abort(400)
        with state() as db:
            row=db.execute("""SELECT * FROM items WHERE code=? AND selected=1 AND status IN ('可预览','需处理')
                              AND resume_engine='Resume Matcher' AND version!='' AND channel='北森网申'""",(code,)).fetchone()
        if not row or row["version"]!=body.get("version"):
            abort(409,description="简历或投递状态已变化，请重新选择。")
        job=get_job(code,fetch_missing=False)
        if not job["active"] or job["deadline"] and job["deadline"]<date.today().isoformat():
            raise ValueError("岗位已下架或超过截止日期。")
        return row,job


    @bp.post("/api/assist/<action>")
    def assist(action):
        body=request.get_json()
        if action not in ("open","scan","fill","close") or not isinstance(body,dict):
            abort(400)
        return jsonify(assistant.worker.submit(assistant.command,action,body,load_assist_job).result())

    return bp
