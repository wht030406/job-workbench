"""Render Resume Matcher's structured resume as an editable single-column Word file."""
import re
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
from docx.shared import Mm, Pt, RGBColor


def render_resume(resume_data, docx_path, engineering=False):
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Mm(210), Mm(297)
    sec.left_margin, sec.right_margin = Mm(16), Mm(16)
    sec.top_margin, sec.bottom_margin = Mm(16), Mm(15)
    if engineering:
        sec.left_margin = sec.right_margin = Mm(15)
        sec.top_margin = sec.bottom_margin = Mm(12)
    grid = sec._sectPr.find(qn("w:docGrid"))
    if grid is not None:
        sec._sectPr.remove(grid)
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), "微软雅黑")
    normal.font.size = Pt(10.5)
    normal.font.color.rgb = RGBColor.from_string("243239")
    normal.paragraph_format.space_after = Pt(3)
    normal.paragraph_format.line_spacing = Pt(14.5)
    if engineering:
        normal.font.size = Pt(10)
        normal.paragraph_format.space_after = Pt(1)
        normal.paragraph_format.line_spacing = Pt(13)
    profile = resume_data["personalInfo"]
    chinese = bool(re.search(r"[\u4e00-\u9fff]", str(profile)+resume_data.get("summary","")))
    accent = "175B64" if engineering else "34465B"

    def run(p, text, size=None, color=None, bold=False):
        r = p.add_run(text)
        r.bold = bold
        if size:
            r.font.size = Pt(size)
        if color:
            r.font.color.rgb = RGBColor.from_string(color)
        return r

    def heading(text):
        p = doc.add_paragraph(style="Heading 1")
        p.paragraph_format.line_spacing = Pt(18)
        p.paragraph_format.space_before = Pt(6)
        p.paragraph_format.space_after = Pt(3)
        p.paragraph_format.keep_with_next = True
        run(p, text, 13, accent, True)
        if engineering:
            p.paragraph_format.space_before = Pt(4)
            p.paragraph_format.space_after = Pt(2)
            p.paragraph_format.line_spacing = Pt(16)
        border = OxmlElement("w:pBdr")
        rule = OxmlElement("w:bottom")
        for key, val in {"val":"single","sz":"4","space":"1","color":"A9C0C3"}.items():
            rule.set(qn("w:" + key), val)
        border.append(rule)
        p._p.get_or_add_pPr().append(border)

    def entry(title, context, years, keep):
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(3)
        p.paragraph_format.space_after = Pt(2)
        p.paragraph_format.keep_with_next = keep
        p.paragraph_format.tab_stops.add_tab_stop(sec.page_width-sec.left_margin-sec.right_margin, WD_TAB_ALIGNMENT.RIGHT)
        run(p, title, 11.5, "172D36", True)
        if context:
            run(p, "  ·  "+context, 10, "445A62")
        if years:
            run(p, "\t"+years, 9.5, "455C65")

    def bullet(text, keep_next=False):
        p = doc.add_paragraph()
        p.paragraph_format.left_indent = Mm(4)
        p.paragraph_format.first_line_indent = Mm(-4)
        p.paragraph_format.keep_together = True
        p.paragraph_format.keep_with_next = keep_next
        run(p, "•  ", 10, accent)
        run(p, text)

    p = doc.add_paragraph(style="Title")
    p.paragraph_format.line_spacing = Pt(35)
    p.paragraph_format.space_after = Pt(2)
    if not engineering:
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title = run(p, profile["name"], 24, "131C25", True)
    title.font.name = "Calibri"
    title._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), "微软雅黑")
    props = doc.styles["Title"]._element.get_or_add_pPr()
    border = props.find(qn("w:pBdr"))
    if border is not None:
        props.remove(border)
    if engineering and profile.get("title"):
        run(p, "    " + profile["title"], 12, accent, True)
    elif profile.get("title"):
        role = doc.add_paragraph()
        role.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run(role, profile["title"], 11.5, accent, True)
    contacts = [profile.get(k) for k in ("phone","email","location","website","linkedin","github")]
    contact = doc.add_paragraph()
    if not engineering:
        contact.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run(contact, "    |    ".join(filter(None,contacts)), 10, "435860")
    default_labels = {
        "summary": ("个人简介", "Summary"), "education": ("教育背景", "Education"),
        "workExperience": ("实习与科研经历", "Experience"), "personalProjects": ("项目经历", "Projects"),
        "additional": ("专业技能", "Skills"),
    }
    metadata = resume_data.get("sectionMeta") or [
        {"key":key, "displayName":names[0 if chinese else 1]} for key,names in default_labels.items()
    ]
    for meta in sorted(metadata, key=lambda m: m.get("order", 0)):
        key = meta["key"]
        if meta.get("isVisible") is False or key == "personalInfo":
            continue
        value = resume_data.get(key) or (resume_data.get("customSections") or {}).get(key)
        if not value or (key == "additional" and not any(value.values())):
            continue
        heading(meta["displayName"])
        if key == "summary":
            doc.add_paragraph(value)
        elif key == "additional":
            for field, zh, en in [("technicalSkills","技术技能","Technical skills"),("languages","语言","Languages"),
                                  ("certificationsTraining","资格与培训","Certifications"),("awards","荣誉奖项","Awards")]:
                if value.get(field):
                    p = doc.add_paragraph()
                    run(p, (zh+"　" if chinese else en+"  "), bold=True)
                    run(p, " · ".join(value[field]))
        elif key in ("education", "workExperience", "personalProjects"):
            for item in value:
                if key == "education":
                    entry(item["institution"], item.get("degree"), item.get("years"), bool(item.get("description")))
                    if item.get("description"):
                        doc.add_paragraph(item["description"])
                else:
                    title, role = ("company","title") if key == "workExperience" else ("name","role")
                    lines = item.get("description") or []
                    entry(item[title], item.get(role), item.get("years"), bool(lines))
                    for index, line in enumerate(lines):
                        bullet(line, index < len(lines)-1 and len(lines) <= 3)
        else:
            for item in value.get("items") or []:
                entry(item["title"], item.get("subtitle"), item.get("years"), bool(item.get("description")))
                for line in item.get("description") or []:
                    bullet(line)
            for line in value.get("strings") or []:
                if engineering and "　" in line:
                    lead, detail = line.split("　", 1)
                    p = doc.add_paragraph()
                    run(p, lead, bold=True)
                    run(p, "　"+detail)
                else:
                    doc.add_paragraph(line)
            if value.get("text"):
                doc.add_paragraph(value["text"])
    if (Path(docx_path).parent/"重点.json").is_file() and not engineering:
        sec.top_margin = sec.bottom_margin = Mm(12)
        sec.left_margin = sec.right_margin = Mm(14)
        normal.paragraph_format.line_spacing = Pt(13.5 if chinese else 14)
        normal.paragraph_format.space_after = Pt(1.5 if chinese else 2)
        for paragraph in doc.paragraphs:
            if paragraph.style.name == "Heading 1":
                paragraph.paragraph_format.space_before = Pt(4)
                paragraph.paragraph_format.space_after = Pt(2)
    doc.core_properties.title = profile["name"]+" "+profile.get("title","")
    doc.core_properties.author = profile["name"]
    doc.save(Path(docx_path))
