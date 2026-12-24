"""Generate and validate the two-page resume, using a confirmed base when available."""
import json
import uuid

from src.resume.matcher_bridge import export_review, tailor_job, run_matcher, save_json
from src.resume.matcher_evidence import collect_evidence
from src.application.errors import NeedsInput


def make_resume(job, template, progress, *, output, personal, doc_python, codex_json, materials):
    if not job.get("description","").strip():
        raise NeedsInput("来源未提供岗位正文，请从招聘原文补充岗位描述。")
    directory = output / job["code"] / uuid.uuid4().hex
    directory.mkdir(parents=True)
    master_path = personal / "master.json"
    progress("正在整理个人经历与岗位要求", 3)
    if master_path.is_file():
        master = json.loads(master_path.read_text(encoding="utf-8-sig"))
        from src.resume import resume_fast
        base = resume_fast.load_base(master, job)
        if base:
            return resume_fast.generate(job, directory, base, master, codex_json, doc_python, template, progress)
        evidence = {}
        for section in ("profile", "summary", "additional"):
            evidence["master.json#" + section] = json.dumps(master[section], ensure_ascii=False)
        for section in ("education", "experiences", "personalProjects", "publications", "competitions"):
            for item in master.get(section, []):
                evidence[f"master.json#{section}/{item['id']}"] = json.dumps(item, ensure_ascii=False)
    else:
        files = materials()
        if not files:
            raise NeedsInput("请在「个人材料」添加旧简历或经历后，重新生成。")
        evidence = collect_evidence(job, files, directory, codex_json, doc_python)
    fit_feedback = ""
    for attempt in range(2):
        progress("正在按页数要求精简简历" if attempt else "正在为这个岗位选择经历、撰写底稿", 93 if attempt else 5)
        resume = tailor_job(job, directory, evidence, codex_json, fit_feedback, progress=progress)
        progress("正在排版并导出 Word、PDF 和预览图", 92)
        export_review(directory, resume, doc_python, template=template)
        pages = json.loads((directory/"check.json").read_text(encoding="utf-8"))["page_count"]
        if pages == 2:
            break
        if attempt:
            raise NeedsInput(f"调整后 PDF 为 {pages} 页，请切换模板或调整选材。")
        fit_feedback = (f"上版实际导出 {pages} 页。请对照母版逐项保留正式经历，必须完整两页。"
                        "重点经历保留方法与结果，其余压成短句，合并同源成果、删去重复背景。上一版如下："
                        + json.dumps(resume, ensure_ascii=False))
        directory = output / job["code"] / uuid.uuid4().hex
        directory.mkdir(parents=True)
    progress("正在检查最终 PDF", 98)
    parse_report = run_matcher("parse_check_file", store=directory/"matcher-db", file_path=str(directory/"resume.pdf"))
    save_json(directory/"matcher-parse.json", parse_report)
    return directory
