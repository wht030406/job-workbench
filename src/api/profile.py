"""Local materials and in-memory sender settings."""
from pathlib import Path
import re
import secrets

from flask import Blueprint, abort, jsonify, request, send_file

from src.resume import material_library as library
from src.application import workbench_tasks as tasks


def blueprint(mail_settings):
    bp = Blueprint("profile", __name__)

    @bp.get("/api/materials")
    def materials_list():
        groups,files=library.grouped_files(tasks.materials())
        return jsonify(groups=groups,files=files,sender=mail_settings.get("sender",""))


    @bp.get("/api/materials/file/<key>")
    def material_file(key):
        for path in tasks.materials():
            if library.file_key(path)==key:
                return send_file(path,as_attachment=True)
        abort(404)


    @bp.post("/api/materials")
    def upload():
        f=request.files["file"]
        name=Path(f.filename or "").name
        if Path(name).suffix.lower() not in (".docx",".pdf",".txt",".md",".json") or re.search(r'[<>:"/\\|?*\x00-\x1f]',name) or Path(name).is_reserved():
            abort(400,description="请选择 Word、PDF、文本或 JSON 文件。")
        category=request.form.get("category",library.INBOX)
        project=request.form.get("project","")
        if category not in library.CATALOG or (project and (Path(project).name != project or project in (".","..") or re.search(r'[<>:"/\\|?*\x00-\x1f]',project))):
            abort(400,description="请选择已有的材料分类和项目。")
        group_dir=tasks.PERSONAL/library.SORTED/category
        if project and project not in {e["name"] for e in library.CATALOG[category]} and not (group_dir/project).is_dir():
            abort(400,description="项目目录不存在。")
        folder=group_dir/(project or ("待归类原件" if category==library.INBOX else "新增材料"))
        if folder.resolve()!=folder or ":" in name or name.endswith((".", " ")):
            abort(400,description="材料保存路径无效。")
        folder.mkdir(parents=True,exist_ok=True)
        dest=folder/name
        if dest.exists():
            dest=dest.with_name(dest.stem+"-"+secrets.token_hex(3)+dest.suffix)
        with dest.open("xb") as fp:
            f.save(fp)
        return jsonify(name=dest.name)


    @bp.post("/api/mail")
    def mail():
        b=request.get_json()
        if not b.get("sender"):
            mail_settings.clear()
        else:
            if not re.fullmatch(r"[\w.+-]+@[\w.-]+\.\w+",b["sender"]) or not re.fullmatch(r"[\w.-]+",b["host"]):
                raise ValueError("邮箱或 SMTP 服务器地址无效。")
            mail_settings.update(sender=b["sender"],host=b["host"],port=int(b.get("port",465)),password=b["password"])
        return jsonify(ok=True)

    return bp
