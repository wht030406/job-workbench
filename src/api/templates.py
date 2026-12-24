"""Template previews, preferences and version-safe styling."""
from datetime import datetime
import json
from pathlib import Path

from flask import Blueprint, abort, jsonify, request, send_file

from src.resume import resume_styles as styles
from src.application import workbench_tasks as tasks
from .storage import CODES


def default_template(db):
    saved=db.execute("SELECT value FROM preferences WHERE key='template'").fetchone()
    return saved[0] if saved else styles.DEFAULT


def blueprint(state, assistant):
    bp = Blueprint("templates", __name__)

    @bp.get("/api/templates")
    def template_list():
        from src.resume.matcher_templates import TEMPLATE_CATALOG
        with state() as db:
            default=default_template(db)
        cards=[]
        for key,label in TEMPLATE_CATALOG.items():
            folder=styles.PREVIEWS/key
            if not all((folder/f).is_file() for f in ("preview.png","sample.pdf","check.json")):
                continue
            pages=json.loads((folder/"check.json").read_text(encoding="utf-8"))["page_count"]
            prefix=f"/api/template/sample/{key}/"
            cards.append(dict(id=key,label=label,pages=pages,preview=prefix+"preview",pdf=prefix+"pdf"))
        return jsonify(templates=cards,default_template=default)


    @bp.get("/api/template/sample/<key>/<ext>")
    def template_sample(key,ext):
        from src.resume.matcher_templates import TEMPLATE_CATALOG
        if key not in TEMPLATE_CATALOG or ext not in ("pdf","preview"):
            abort(404)
        file=styles.PREVIEWS/key/("sample.pdf" if ext=="pdf" else "preview.png")
        if not file.is_file():
            abort(404)
        return send_file(file,download_name=f"简历模板-{key}"+file.suffix)


    @bp.post("/api/template/default")
    def save_default_template():
        key=styles.validate_style(request.get_json().get("template"))
        with state() as db:
            db.execute("INSERT OR REPLACE INTO preferences(key,value) VALUES('template',?)",(key,))
        return jsonify(ok=True,default_template=key)


    @bp.post("/api/template/apply")
    def apply_template():
        body=request.get_json()
        code,version=body.get("code"),body.get("version")
        key=styles.validate_style(body.get("template"))
        if not isinstance(code,str) or not CODES.fullmatch(code) or not version:
            abort(400)
        if assistant.code==code:
            abort(409,description="请先结束该岗位的智能填表。")
        with state() as db:
            row=db.execute("SELECT folder FROM items WHERE code=? AND version=? AND status='可预览' AND resume_engine='Resume Matcher' AND template_id!='uploaded-pdf'",(code,version)).fetchone()
        if not row:
            abort(409,description="简历版本或状态已变化，请刷新后再选样式。")
        folder=Path(row["folder"]).resolve()
        if not folder.is_relative_to(tasks.OUTPUT.resolve()):
            abort(400)
        styled=styles.render_variant(folder,key,tasks.DOC_PY)
        new_version=tasks.digest(styled/"resume.pdf")
        with state() as db:
            db.execute("BEGIN IMMEDIATE")
            if assistant.code==code:
                abort(409,description="请先结束该岗位的智能填表。")
            changed=db.execute("""UPDATE items SET template_id=?,folder=?,version=?,stamp=?
                WHERE code=? AND version=? AND status='可预览' AND resume_engine='Resume Matcher'""",
                (key,str(styled),new_version,datetime.now().isoformat(timespec="seconds"),code,version))
            if not changed.rowcount:
                abort(409,description="简历正在更新，请刷新后再试。")
        return jsonify(ok=True,version=new_version,template=key)

    return bp
