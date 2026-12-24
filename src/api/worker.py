"""Coordinate generation, version checks, delivery and interrupted receipts."""
from datetime import date
import json
import logging
from pathlib import Path
from time import time

from src.resume import resume_examples as examples
from src.application import workbench_tasks as tasks
from src.tracking import eligibility, progress as tracking_progress


def execute_one(code, action, template, *, state, update, get_job, mail_settings):
    archive = None
    attempted = False
    def before_submit():
        nonlocal attempted
        update(code,note="正在提交，等待回执",submit_phase="sending")
        attempted=True
    try:
        percent = 0
        def progress(message, milestone):
            nonlocal percent
            percent = max(percent, milestone)
            update(code,note=message,generation_percent=percent)
        if action in ("generate","regenerate"):
            started=int(time())
            update(code,note="正在读取岗位原文",generation_started=started,generation_percent=1)
        job=get_job(code)
        if not job["active"] or job["deadline"] and job["deadline"]<date.today().isoformat():
            raise tasks.NeedsInput("岗位已下架或超过截止日期。")
        if action in ("generate","regenerate"):
            reusable=action=="generate" and examples.reusable(tasks.OUTPUT,job,template,tasks.PERSONAL/"master.json")
            if reusable:
                folder,example=reusable
                template=example["template"]
                generation_note="复用了已修改终稿 · "+example["title"]
            else:
                folder=tasks.make_resume(job,template=template,progress=progress)
                generation_note=""
            profile=json.loads((folder/"payload.json").read_text(encoding="utf-8"))["profile"]
            subject=f"应聘 {job['title']} - {profile['name']}"
            update(code,status="可预览",note=generation_note,folder=str(folder),version=tasks.digest(folder/"resume.pdf"),
                   resume_engine="Resume Matcher",template_id=template or "",generation_percent=100,
                   generation_seconds=max(1,int(time())-started),
                   channel=job["channel"],recipient=job["recipient"],subject=subject,target_url=job.get("official",job["url"]))
            return
        with state() as db:
            item=db.execute("SELECT * FROM items WHERE code=?",(code,)).fetchone()
        folder=Path(item["folder"])
        pdf=folder/"resume.pdf"
        if not pdf.is_file() or tasks.digest(pdf)!=item["version"]:
            raise tasks.NeedsInput("该版文件已变更，请重新生成并预览。")
        profile=json.loads((folder/"payload.json").read_text(encoding="utf-8"))["profile"]
        job["url"]=job.get("official",job["url"])
        if (job["channel"],job["recipient"],job["url"])!=(item["channel"],item["recipient"],item["target_url"]):
            raise tasks.NeedsInput("招聘渠道发生变化，请重新生成并核对。")
        if job["channel"] not in ("招聘邮箱", "北森网申"):
            raise tasks.NeedsInput("请在招聘原文完成此岗位的申请。")
        with state() as db:
            policy=eligibility.policy_for(db,job["company"],job.get("graduation","") or "")
            allowed,limit_note,_=eligibility.check_attempts(db,job,policy)
        if not allowed:
            raise tasks.NeedsInput(limit_note)
        archive, record = tasks.archive_submission(job, item, folder)
        pdf = archive/"resume.pdf"
        if job["channel"]=="招聘邮箱":
            status,receipt=tasks.apply_email(job,job["recipient"],profile,pdf,mail_settings.copy(),before_submit=before_submit)
        else:
            status,receipt=tasks.apply_site(job,profile,pdf,before_submit=before_submit)
        attempted = True
        tasks.write_submission(archive, record, status, receipt)
        update(code,status=status,receipt=receipt,note="")
    except (Exception,SystemExit) as e:
        if action=="regenerate":
            update(code,status="可预览",note="更新失败，已保留上一版。"+str(e)[:400])
            return
        uncertain=isinstance(e,tasks.Uncertain) or (attempted and not isinstance(e,tasks.NeedsInput))
        status="待核实" if uncertain else "需处理"
        note=str(e)[:500] or "任务未完成"
        if action=="submit" and not isinstance(e,(tasks.NeedsInput,tasks.Uncertain)):
            if uncertain:
                note="提交后未能确认结果。请核对官网或已发送邮件，避免重复投递。"
            elif archive:
                note="提交前中断，未执行最终提交。请检查网页、登录状态或邮箱连接。"
        if archive and record.get("status") not in ("已提交","邮件已发送"):
            try:
                tasks.write_submission(archive,record,status,note)
            except OSError:
                note+=" 归档写入失败，请检查磁盘。"
        update(code,status=status,note=note)
    else:
        # Once the receipt is saved, tracking failures must not undo confirmation.
        try:
            with state() as db:
                key=eligibility.archive_key(archive/"投递记录.json", tasks.OUTPUT/"投递归档")
                eligibility.record_attempt(db, job, dedupe_key=key)
                tracking_progress.plan(db,code,status)
        except Exception:
            logging.getLogger(__name__).exception("Tracking failed for %s, will rebuild on startup", code)
