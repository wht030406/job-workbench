"""Immutable PDF variants of a saved application; changing design never calls the writer."""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from threading import Lock

PREVIEWS = Path(__file__).resolve().parents[2] / "data/template-previews"
DEFAULT = "swiss-single"


def validate_style(value):
    from src.resume.matcher_templates import TEMPLATE_CATALOG
    if not isinstance(value, str) or value not in TEMPLATE_CATALOG:
        raise ValueError("请选择模板库中已有的样式。")
    return value


@lru_cache(maxsize=64)
def render_lock(path):
    return Lock()


def style_folder(source, style):
    validate_style(style)
    folder = Path(source).resolve()
    if folder.parent.name == "pdf-templates":
        folder = folder.parent.parent
    fingerprint = hashlib.sha256((folder/"岗位版.json").read_bytes()).hexdigest()[:16]
    return folder/"pdf-templates"/f"{style}-{fingerprint}"


def render_variant(source, style, doc_python):
    from src.resume.matcher_templates import render_template
    target = style_folder(source, style)
    source = target.parent.parent
    with render_lock(target):
        if (target/"check.json").is_file():
            require_job_page_count(target)
            return target
        target.parent.mkdir(exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix=".render-",dir=target.parent))
        try:
            for name in ("岗位版.json","payload.json","resume.docx"):
                shutil.copy2(source/name,stage/name)
            data = json.loads((stage/"岗位版.json").read_text(encoding="utf-8"))
            if style == "engineering-cn":
                from src.resume.matcher_bridge import export_review
                export_review(stage, data, doc_python, template=style)
            else:
                render_template(data, style, stage/"resume.pdf")
                subprocess.run([str(doc_python),str(Path(__file__).resolve()),str(stage)],
                               check=True, timeout=90, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            require_job_page_count(stage)
            # A second local server can have completed the same immutable variant.
            if not (target/"check.json").is_file():
                stage.rename(target)
            return target
        finally:
            if stage.exists():
                shutil.rmtree(stage)


def require_job_page_count(folder):
    pages = json.loads((folder/"check.json").read_text(encoding="utf-8"))["page_count"]
    if pages not in (1, 2):
        raise ValueError(f"此模板下简历为 {pages} 页，请将岗位简历控制在一至两页。")


def check_pages(folder, uploaded=False):
    import pypdfium2 as pdfium
    data = {} if uploaded else json.loads((folder/"岗位版.json").read_text(encoding="utf-8"))
    (folder/"pages").mkdir()
    text = []
    with pdfium.PdfDocument(folder/"resume.pdf") as pdf:
        pages = len(pdf)
        if uploaded and pages not in (1,2):
            raise ValueError("终稿须为一至两页。")
        for i in range(pages):
            page = pdf[i]
            layer = page.get_textpage()
            text.append(layer.get_text_bounded())
            layer.close()
            scale=min(1.5,1800/max(page.get_size())) if uploaded else 1.5
            image = page.render(scale=scale)
            image.to_pil().save(folder/"pages"/f"page-{i+1:03d}.png")
            image.close()
            page.close()
    contents = "".join("".join(text).split()).casefold()
    if uploaded:
        (folder/"终稿文字.json").write_text(json.dumps(text,ensure_ascii=False),encoding="utf8")
    for field in ("name","email"):
        value = data.get("personalInfo",{}).get(field)
        if value and "".join(value.split()).casefold() not in contents:
            raise ValueError("导出的 PDF 缺少可读取的"+field)
    if not pages or (not uploaded and any(not t.strip() for t in text)):
        raise ValueError("导出的 PDF 包含空白页。")
    (folder/"check.json").write_text(json.dumps({"ok":True,"page_count":pages}),encoding="utf-8")


if __name__=="__main__":
    check_pages(Path(sys.argv[1]),uploaded="--uploaded" in sys.argv)
