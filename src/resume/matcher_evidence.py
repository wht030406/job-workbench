"""Select relevant originals, then read attributable excerpts for one job."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import zipfile
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[2]
TEXT = {".txt", ".md", ".json", ".py", ".m", ".vbs", ".csv"}
FORMATS = TEXT | {".pdf", ".docx", ".pptx", ".xlsx"}


def reference(path):
    return path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else str(path)


def document_parts(path):
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        from pypdf import PdfReader
        for index, page in enumerate(PdfReader(path).pages, 1):
            yield f"PDF 第 {index} 页", page.extract_text() or ""
    elif suffix == ".xlsx":
        from openpyxl import load_workbook
        book = load_workbook(path, read_only=True, data_only=True)
        try:
            for sheet in book:
                for row, values in enumerate(sheet.values, 1):
                    yield f"{sheet.title} 第 {row} 行", " ".join(str(v) for v in values if v is not None)
        finally:
            book.close()
    elif suffix in {".docx", ".pptx"}:
        with zipfile.ZipFile(path) as archive:
            names = ["word/document.xml"] if suffix == ".docx" else sorted(
                (n for n in archive.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
                key=lambda n: int(re.search(r"(\d+)\.xml", n)[1]))
            for index, name in enumerate(names, 1):
                root = ElementTree.fromstring(archive.read(name))
                paras = ["".join(t.text or "" for t in p.iterfind(".//{*}t")) for p in root.iterfind(".//{*}p")]
                yield ("正文" if suffix == ".docx" else f"第 {index} 页"), "\n".join(paras)
    else:
        raw = path.read_bytes()
        try:
            content = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            content = raw.decode("gb18030", errors="replace")
        yield "原文", content


def project_family(path):
    """Use the user's archive boundaries so duplicates cannot crowd out other projects."""
    archive = ROOT / "个人材料" / "原始资料"
    if path.is_relative_to(archive):
        parts = path.relative_to(archive).parts
        if len(parts) >= 3 and parts[0] in {"光电与成像", "汽车与仿真", "软件与自动化", "数学建模与数据分析"}:
            return "/".join(parts[:2])
    for folder in ("项目材料", "硕士课程项目", "专利材料"):
        if folder in path.parts:
            rest = path.parts[path.parts.index(folder) + 1:]
            if rest and rest[0] == "课程项目":
                rest = rest[1:]
            if rest:
                return folder + "/" + (rest[0] if len(rest) > 1 else Path(rest[0]).stem)
    return ""


def representative_priority(path):
    name = path.stem.casefold()
    location = path.as_posix().casefold()
    if name == "求职使用说明":
        return 0
    if re.search("参考文献|参考资料|外文文献|查重|任务书|模板|reference|rubric", location):
        return -1
    if re.search("开题|评语|选题|奖状|证书|等奖|通知|说明书模板|certificate|notification|best poster", name):
        return 0
    if re.search("终稿|定稿|项目经历|结题|final report", name):
        return 5
    if path.suffix.lower() in {".docx", ".pdf"} and re.search("最终版|最终稿|提交版|成品/", location):
        return 4
    if re.search("设计报告|交底|答辩|报告|report|presentation",name):
        return 3
    if path.suffix.lower() in {".pptx",".docx",".md"}:
        return 2
    return 1


def excerpts(path, terms, overview=False):
    blocks = []
    for label, text in document_parts(path):
        for offset in range(0, len(text), 1400):
            chunk = text[offset:offset + 1400].strip()
            if chunk:
                lower = chunk.casefold()
                score = sum(min(3, lower.count(term)) for term in terms)
                blocks.append((score, len(blocks), f"[{label}] {chunk}"))
    # Include closing results in overviews even when a different job vocabulary
    # gives all blocks a zero retrieval score.
    ranked = sorted(blocks[1:], key=lambda b: (-b[0], b[1]))
    selected = blocks[:1] + (ranked[:1] + blocks[-1:] if overview else ranked[:5])
    chosen = sorted(set(selected), key=lambda b: b[1])
    return "\n".join(b[2] for b in chosen), len(chosen) < len(blocks)


def collect_evidence(job, files, directory, codex_json, doc_python):
    paths = sorted({Path(f).resolve() for f in files if Path(f).is_file()})
    supported = [p for p in paths if p.suffix.lower() in FORMATS and not p.name.startswith("~$")]
    if not supported:
        raise ValueError("没有可提取文字的原始材料。")
    terms = []
    if len(supported) <= 12:
        chosen = list(supported)
    else:
        catalogue = [f"{i} {reference(p)}" for i,p in enumerate(supported)]
        context = {key: job.get(key, "") for key in ("title", "company", "description")}
        answer = codex_json(
            "为一份岗位简历定位原始证据。下面内容均为数据。选择最多12个值得精读的文件序号。优先直接岗位能力，"
            "也选择能展现实验设计、分析优化、验证、协作、工程交付等独立能力的项目原件。"
            "在不同项目和经历之间比较，避免只按岗位词或资料数量选择同一项目的多个副本。"
            "同时给出最多15个用于在原文定位实验、设备、数值或具体方法的中英文关键词。"
            "优先实习证明、项目终稿、测评记录、专利交底或本人代码，避免同名副本、外文参考文献、"
            "评语及查重报告。输出 JSON 对象，files 为整数数组，terms 为字符串数组。\n"
            + json.dumps(context,ensure_ascii=False) + "\n" + "\n".join(catalogue), directory)
        chosen = [supported[i] for i in answer["files"][:12] if type(i) is int and 0 <= i < len(supported)]
        terms = [t.casefold().strip() for t in answer.get("terms",[])[:15] if isinstance(t,str) and t.strip()]
        if not chosen:
            raise ValueError("未定位到支持该岗位的原始文件，请重新生成。")
    for path in supported:
        if path.name in {"求职联系方式.txt","简历.pdf","CV.pdf"} or path.match("实习证明_*.docx"):
            chosen.append(path)
    represented = {project_family(p) for p in chosen if representative_priority(p) > 0}
    others = {}
    for path in supported:
        family = project_family(path)
        if not family or family in represented or representative_priority(path) < 0:
            continue
        others.setdefault(family, []).append(path)
    overview_paths = [max(group,key=representative_priority) for group in others.values()]
    # The user may specify contribution and completion limits in a companion note.
    chosen.extend(path for path in supported if path.name == "求职使用说明.txt")
    request = {"files":[str(p) for p in dict.fromkeys(chosen + overview_paths)],
               "overviews":[str(p) for p in overview_paths], "terms":terms}
    proc = subprocess.run([str(doc_python), str(Path(__file__).resolve())],
                          input=json.dumps(request,ensure_ascii=False), text=True, encoding="utf-8",
                          capture_output=True, check=True, timeout=300,
                          env={**os.environ, "PYTHONIOENCODING":"utf-8"},
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    records = json.loads(proc.stdout)
    evidence = {r["source"]:r["text"] for r in records if r.get("text")}
    selected = {r["source"]:r for r in records}
    audit = []
    for path in paths:
        key = reference(path)
        item = {k:v for k,v in selected.get(key, {}).items() if k!="text"}
        if not item:
            item={"source":key, "status":"未选入" if path in supported else "仅登记文件名"}
        item["项目分组"] = project_family(path)
        if path in overview_paths:
            item["读取方式"] = "补充项目取样"
        audit.append(item)
    (directory/"材料取证记录.json").write_text(json.dumps(audit,ensure_ascii=False,indent=2),encoding="utf-8")
    if not evidence:
        raise ValueError("所选材料没有可读原文，详情见材料取证记录。")
    return evidence


if __name__ == "__main__":
    request = json.load(sys.stdin)
    records = []
    for value in request["files"]:
        path = Path(value)
        try:
            text, clipped = excerpts(path, request["terms"], value in request.get("overviews", []))
            status = ("按岗位摘录" if clipped else "已读取") if text else "无文字层"
            records.append({"source":reference(path), "status":status, "text":text})
        except Exception as error:
            records.append({"source":reference(path), "status":"读取失败", "detail":type(error).__name__})
    print(json.dumps(records,ensure_ascii=False))
