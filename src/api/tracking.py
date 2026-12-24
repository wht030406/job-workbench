"""Tracking, candidate preferences and calendar endpoints."""
from contextlib import closing

from flask import Blueprint, Response, abort, jsonify, request

from src.tracking import timeline, reminders, eligibility, mail_sync, calendar_sync, progress
from .storage import CODES


def blueprint(state, catalogue, get_job, tracked_items, progress_job):
    bp = Blueprint("tracking", __name__)

    @bp.get("/api/events")
    def events():
        q=request.args
        code=q.get("code") or None
        if code and not CODES.fullmatch(code):
            abort(404)
        kind=q.get("kind") or None
        if kind and kind not in timeline.KINDS:
            abort(400,description="未知的事件类型。")
        before=q.get("before_id")
        with state() as db:
            rows=timeline.query_events(db,code=code,kind=kind,limit=q.get("limit",50),
                                       before_id=int(before) if before else None,
                                       utc_offset=eligibility.profile(db)["utc_offset"])
        return jsonify(rows=rows)


    @bp.get("/api/timeline/<code>")
    def job_timeline(code):
        if not CODES.fullmatch(code):
            abort(404)
        with state() as db:
            rows=timeline.query_events(db,code=code,limit=request.args.get("limit",50),
                                       before_id=int(request.args["before_id"]) if request.args.get("before_id") else None,
                                       utc_offset=eligibility.profile(db)["utc_offset"])
        return jsonify(rows=rows)


    @bp.get("/api/profile")
    def candidate_profile():
        with state() as db:
            return jsonify(eligibility.profile(db))


    @bp.post("/api/profile")
    def save_candidate_profile():
        with state() as db:
            eligibility.save_profile(db,request.get_json())
            timeline.record_event(db,"manual","更新毕业档案",source="user")
        return jsonify(ok=True)


    @bp.get("/api/policies")
    def policy_list():
        with state() as db:
            return jsonify(rows=eligibility.policies(db),attempts=[
                dict(r) for r in db.execute("SELECT company,season,count(*) AS count,max(submitted_at) AS last FROM attempts GROUP BY company,season")])


    @bp.post("/api/policy")
    def save_policy():
        with state() as db:
            eligibility.save_policy(db,request.get_json())
            timeline.record_event(db,"manual","维护公司毕业认定规则",source="user")
        return jsonify(ok=True)


    @bp.get("/api/policy/suggest/<code>")
    def suggest_policy(code):
        if not CODES.fullmatch(code):
            abort(404)
        j=get_job(code,fetch_missing=False)
        return jsonify(suggestion=eligibility.suggest_from_text(j.get("description","")))


    @bp.get("/api/reminders")
    def reminder_list():
        with state() as db:
            return jsonify(rows=reminders.rows(db),utc_offset=eligibility.profile(db)["utc_offset"])


    @bp.post("/api/reminder/dismiss")
    def dismiss_reminder():
        key=request.get_json().get("key","")
        with state() as db:
            changed=reminders.dismiss(db,key)
        if not changed:
            abort(404)
        return jsonify(ok=True)


    @bp.get("/api/reminder/<key>.ics")
    def reminder_ics(key):
        with state() as db:
            row=db.execute("SELECT * FROM reminders WHERE dedupe_key=?",(key,)).fetchone()
            if not row:
                abort(404)
            content=reminders.ics(dict(row))
        response=Response(content,mimetype="text/calendar")
        response.headers["Content-Disposition"]='attachment; filename="deadline.ics"'
        return response


    @bp.get("/api/mail/config")
    def mailbox_config():
        return jsonify(configured=mail_sync.connected(),**{key:mail_sync.CONFIG.get(key,"")
            for key in ("host","port","user","folder")})


    @bp.post("/api/mail/config")
    def save_mailbox():
        body=request.get_json()
        if not body or not body.get("user"):
            mail_sync.clear()
        else:
            mail_sync.configure(body)
        return jsonify(ok=True,configured=mail_sync.connected())


    @bp.post("/api/mail/sync")
    def sync_mailbox():
        with state() as db:
            result=mail_sync.sync(db,tracked_items())
        return jsonify(**result)


    @bp.get("/api/candidates")
    def mail_candidates():
        with state() as db:
            return jsonify(rows=calendar_sync.candidates(db),utc_offset=eligibility.profile(db)["utc_offset"])


    @bp.post("/api/mail/confirm")
    def confirm_candidate():
        body=request.get_json()
        with state() as db:
            payload=calendar_sync.confirm(db,int(body["id"]),str(body.get("code") or ""),
                                          eligibility.profile(db)["utc_offset"],body.get("when_text"))
        return jsonify(ok=True,start_at=payload.get("start_at"),precision=payload.get("precision"))


    @bp.post("/api/mail/reject")
    def reject_candidate():
        with state() as db:
            calendar_sync.reject(db,int(request.get_json()["id"]))
        return jsonify(ok=True)


    @bp.get("/api/calendar")
    def calendar_list():
        with state() as db:
            return jsonify(rows=calendar_sync.confirmed(db))


    @bp.get("/api/calendar/event/<int:event_id>/ics")
    def calendar_event_ics(event_id):
        with state() as db:
            rows=calendar_sync.confirmed(db)
        item=next((r for r in rows if r["id"]==event_id),None)
        if not item or not item["payload"].get("start_at"):
            abort(404)
        response=Response(calendar_sync.event_ics(item),mimetype="text/calendar")
        response.headers["Content-Disposition"]='attachment; filename="interview.ics"'
        return response


    @bp.get("/api/calendar/feed.ics")
    def calendar_feed():
        with state() as db:
            content=calendar_sync.feed(db)
        response=Response(content,mimetype="text/calendar")
        response.headers["Content-Disposition"]='inline; filename="job-workbench.ics"'
        return response


    @bp.get("/api/progress")
    def progress_overview():
        with state() as db, closing(catalogue()) as cat:
            names={r["code"]:(r["title"],r["company"]) for r in cat.execute("SELECT code,title,company FROM jobs")}
            rows=progress.overview(db)
            for row in rows:
                row["title"],row["company"]=names.get(row["code"],("",""))
            return jsonify(rows=rows,candidates=progress.candidates(db))


    @bp.post("/api/progress/check")
    def progress_check():
        code=request.get_json().get("code","")
        if not CODES.fullmatch(code):
            abort(400,description="岗位编号无效。")
        job=progress_job(code)
        if not job:
            abort(404)
        with state() as db:
            return jsonify(**progress.check_site(db,code,job))


    @bp.post("/api/progress/confirm")
    def progress_confirm():
        body=request.get_json()
        with state() as db:
            target=progress.confirm(db,int(body["id"]),str(body.get("status") or ""))
        return jsonify(ok=True,status=target)


    @bp.post("/api/progress/reject")
    def progress_reject():
        with state() as db:
            progress.reject(db,int(request.get_json()["id"]))
        return jsonify(ok=True)


    @bp.post("/api/progress/manual")
    def progress_manual():
        body=request.get_json()
        with state() as db:
            target=progress.manual(db,str(body.get("code") or ""),str(body.get("status") or ""),
                                    str(body.get("reason") or ""))
        return jsonify(ok=True,status=target)

    return bp
