"""Review, edit, upload and download a version of an individual resume."""
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from flask import Blueprint, abort, jsonify, request, send_file

from src.resume import resume_examples as examples
from src.resume import resume_styles as styles
from src.application import workbench_tasks as tasks
from .storage import CODES


def editable_fields(data):
    """Yield only user-visible prose, leaving layout and stable IDs intact."""
    yield "个人简介",data,"summary"
    for section, title in (("education","institution"),("workExperience","company"),("personalProjects","name")):
        for item in data.get(section,[]):
            yield item.get(title) or "经历",item,"description"
    for meta in data.get("sectionMeta",[]):
        custom=data.get("customSections",{}).get(meta["key"],{})
        for item in custom.get("items") or []:
            yield item.get("title") or meta["displayName"],item,"description"
    if data.get("additional") is not None:
        yield "专业技能",data["additional"],"technicalSkills"


def blueprint(state, get_job, assistant, root):
    bp = Blueprint("revisions", __name__)

    @bp.route("/api/revision/<code>/<version>",methods=["GET","POST"])
    def revision(code,version):
        if request.method=="POST" and assistant.code==code:
            abort(409,description="请先结束该岗位的智能填表。")
        with state() as db:
            row=db.execute("""SELECT folder,template_id FROM items WHERE code=? AND version=? AND selected=1
                              AND status='可预览' AND resume_engine='Resume Matcher'""",(code,version)).fetchone()
        if not row:
            abort(409,description="岗位版本或状态已更新，请刷新后重试。")
        source=Path(row["folder"]).resolve()
        if not source.is_relative_to(tasks.OUTPUT.resolve()) or not CODES.fullmatch(code):
            abort(404)
        style=row["template_id"] or styles.DEFAULT
        upload=request.files.get("pdf")
        if upload is None:
            if style=="uploaded-pdf":
                abort(400,description="请在本地修改这份终稿，再上传新版 PDF。")
            data=json.loads((source/"岗位版.json").read_text(encoding="utf-8"))
            fields=list(editable_fields(data))
            if request.method=="GET":
                return jsonify(fields=[dict(label=label,text="\n".join(value) if isinstance(value,list) else value)
                                       for label,obj,key in fields for value in [obj.get(key) or ""]])
            values=request.get_json().get("fields")
            if not isinstance(values,list) or len(values)!=len(fields) or not all(isinstance(v,str) for v in values):
                abort(400,description="正文字段不完整，请重新打开编辑窗口。")
            changes=[]
            for (label,obj,key),value in zip(fields,values):
                previous=obj.get(key) or ""
                previous="\n".join(previous) if isinstance(previous,list) else previous
                if previous!=value.strip():
                    changes.append(dict(section=label,before=previous,after=value.strip()))
                lines=isinstance(obj.get(key),list) or key=="technicalSkills" or (key=="description" and "institution" not in obj)
                obj[key]=[line.strip() for line in value.splitlines() if line.strip()] if lines else value.strip()
        job=get_job(code,fetch_missing=False)
        group=examples.direction(job["title"],job.get("category"))
        parent=tasks.OUTPUT/"简历样例库"/group/code
        parent.mkdir(parents=True,exist_ok=True)
        folder=Path(tempfile.mkdtemp(prefix="revision-",dir=parent))
        try:
            if upload is not None:
                style="uploaded-pdf"
                upload.save(folder/"resume.pdf")
                shutil.copyfile(source/"payload.json",folder/"payload.json")
                result=subprocess.run([str(tasks.DOC_PY),str(root/"src/resume/resume_styles.py"),str(folder),"--uploaded"],
                                      capture_output=True,timeout=90,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
                if result.returncode:
                    raise ValueError("请上传可正常打开的一至两页 PDF。")
            else:
                tasks.export_review(folder,data,tasks.DOC_PY,template=style)
            styles.require_job_page_count(folder)
            digest=tasks.digest(folder/"resume.pdf")
            with state() as db:
                db.execute("BEGIN IMMEDIATE")
                if assistant.code==code:
                    abort(409,description="请先结束该岗位的智能填表。")
                changed=db.execute("""UPDATE items SET folder=?,version=?,template_id=?,note=?,stamp=? WHERE code=?
                                      AND selected=1 AND version=? AND status='可预览'""",
                                   (str(folder),digest,style,"已上传终稿" if upload is not None else "已在线修改",
                                    datetime.now().isoformat(timespec="seconds"),code,version))
                if not changed.rowcount:
                    abort(409,description="岗位版本或状态已更新，请重新核对。")
                review=json.loads((folder/"终稿文字.json").read_text(encoding="utf8")) if upload is not None else changes
                if upload is None and (source/"样例.json").is_file():
                    earlier=json.loads((source/"样例.json").read_text(encoding="utf8"))
                    review=earlier["review"]+review
                master=tasks.PERSONAL/"master.json"
                tasks.save_json(folder/"样例.tmp",dict(code=code,title=job["title"],company=job["company"],description=job["description"],
                    master_hash=tasks.digest(master) if master.is_file() else "",region=job["region"],direction=group,
                    version=digest,template=style,review=review))
                (folder/"样例.tmp").replace(folder/"样例.json")
        except Exception:
            shutil.rmtree(folder)
            raise
        return jsonify(version=digest)


    @bp.get("/api/file/<code>/<version>/<ext>")
    def artifact(code,version,ext):
        if ext not in ("pdf","docx") and not re.fullmatch(r"page-\d{3}\.png",ext):
            abort(404)
        with state() as db:
            r=db.execute("SELECT folder FROM items WHERE code=? AND version=?",(code,version)).fetchone()
        if not r or not version:
            abort(404)
        path=((Path(r[0])/"pages"/ext) if ext.startswith("page-") else Path(r[0])/("resume."+ext)).resolve()
        if not path.is_relative_to(tasks.OUTPUT.resolve()) or not path.is_file():
            abort(404)
        return send_file(path,as_attachment=ext=="docx",download_name=code+"."+ext)

    return bp
