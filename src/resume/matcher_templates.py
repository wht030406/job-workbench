"""Render the compiled upstream Resume Matcher print route without publishing data."""
import json
import mimetypes
from pathlib import Path
import re
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright


TEMPLATE_CATALOG = {
    "engineering-cn": "中文工程简历 · Word 同版",
    "modern-cn": "Modern · 中文工程简历",
    "swiss-single": "Swiss · 单栏",
    "swiss-two-column": "Swiss · 双栏",
    "modern": "Modern · 单栏",
    "modern-two-column": "Modern · 双栏",
    "latex": "LaTeX",
    "clean": "Clean",
    "vivid": "Vivid · 双栏",
    "vivid-single": "Vivid · 单栏",
    "modern-deedy": "Modern Deedy",
    "deedy": "Deedy",
}
DIST = Path(__file__).resolve().parents[2] / "tools/matcher-print/dist"
INDEX = """<!doctype html><html><head><meta charset="UTF-8">
<link rel="stylesheet" href="/globals.css"><link rel="stylesheet" href="/print.css">
<style>:root{--font-noto-sans-sc:"Microsoft YaHei";--font-noto-sans-jp:"Yu Gothic";
--font-noto-sans-kr:"Malgun Gothic"}</style></head><body>
<div id="resume"></div><script src="/print.js"></script></body></html>"""


def render_template(resume_data, template_id, pdf_path):
    if template_id not in TEMPLATE_CATALOG:
        raise ValueError("未知的 Resume Matcher 模板")
    if not (DIST / "print.js").is_file():
        raise RuntimeError("官方打印组件尚未编译，请运行 node tools/matcher-print/build.mjs")
    language = "zh" if re.search(r"[\u4e00-\u9fff]", json.dumps(resume_data,ensure_ascii=False)) else "en"
    def serve(route):
        url = urlsplit(route.request.url)
        if url.hostname != "workbench.invalid":
            route.abort()
        elif url.path == "/":
            route.fulfill(content_type="text/html; charset=utf-8", body=INDEX)
        elif url.path == "/api/v1/resumes":
            route.fulfill(json={"data":{"processed_resume":resume_data}})
        else:
            asset = (DIST / url.path.lstrip("/")).resolve()
            if not asset.is_relative_to(DIST) or not asset.is_file():
                route.fulfill(status=404)
                return
            route.fulfill(path=asset, content_type=mimetypes.guess_type(asset.name)[0] or "application/octet-stream")
    with sync_playwright() as pw:
        with pw.chromium.launch(channel="msedge", headless=True) as browser:
            page = browser.new_page(service_workers="block")
            page.route("**/*", serve)
            page.goto("https://workbench.invalid/", wait_until="load")
            page.emulate_media(media="print")
            base = "modern" if template_id == "modern-cn" else template_id
            page.evaluate("([id,lang]) => window.drawResume(id,lang)", [base,language])
            if not page.locator(".resume-print").count():
                raise RuntimeError("Resume Matcher 打印组件未呈现简历")
            results = (resume_data.get("customSections") or {}).get("custom_results") or {}
            if template_id == "swiss-single" and results.get("strings"):
                page.evaluate("""lines => {
                  const body = [...document.querySelectorAll('.resume-print div')].find(
                    el => !el.children.length && el.textContent === lines.join(', '));
                  if (!body) return;
                  const list = document.createElement('ul');
                  list.style.cssText = 'list-style:disc;padding-left:1.3em;margin:0';
                  for (const line of lines) {
                    const item = document.createElement('li');
                    item.textContent = line;
                    item.style.marginBottom = '2pt';
                    list.append(item);
                  }
                  body.replaceChildren(list);
                }""", results["strings"])
            if template_id == "modern-cn":
                preset = DIST.parent / "modern-cn.js"
                page.evaluate(preset.read_text(encoding="utf-8"), resume_data)
            page.evaluate("document.fonts.ready")
            margin = dict.fromkeys(("top","bottom","left","right"),"10mm")
            pdf = page.pdf(format="A4", margin=margin, print_background=True)
            if (Path(pdf_path).parent/"重点.json").is_file():
                # Chromium emits uncompressed page dictionaries. Try slightly wider
                # print areas before the independent PDFium page-count check.
                for mm in (9,8):
                    if len(re.findall(rb"/Type\s*/Page\b", pdf)) <= 2:
                        break
                    pdf = page.pdf(format="A4", margin=dict.fromkeys(margin,f"{mm}mm"), print_background=True)
            Path(pdf_path).write_bytes(pdf)
    return Path(pdf_path)
