"""Configured entry points for the workbench and existing automation scripts.

Keep local file roots and the replaceable model and network dependencies here.
The underlying services have no dependency on Flask or the queue database.
"""
import os
from pathlib import Path
import smtplib
import subprocess

from src.catalog.runtime import ROOT
from src.resume import material_library
from src.resume.matcher_bridge import export_review, tailor_job, run_matcher, save_json
from src.resume.matcher_evidence import collect_evidence
from src.application import archive, email_delivery, site_delivery
from src.resume import resumes
from src.application.archive import digest, write_submission
from src.application.channels import page_text, public_url, recruiting_email, route, verify_identity
from src.application.codex import codex_json, find_codex, windows_codex_install
from src.application.email_delivery import mail_contents
from src.application.errors import NeedsInput, Uncertain
from src.application.site_delivery import submit_form


PERSONAL = ROOT / "个人材料"
OUTPUT = ROOT / "投递材料"
DOC_PY = Path(os.environ.get("WORKBENCH_DOC_PYTHON",
    Path.home()/".cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe"))


def materials():
    return list(material_library.originals())


def make_resume(job, template=None, progress=lambda message, milestone: None):
    return resumes.make_resume(job, template, progress, output=OUTPUT, personal=PERSONAL,
                               doc_python=DOC_PY, codex_json=codex_json, materials=materials)


def archive_submission(job, item, folder):
    return archive.archive_submission(job, item, folder, output=OUTPUT)


def apply_email(job, recipient, profile, path, mail, *, before_submit=lambda: None):
    return email_delivery.apply_email(job, recipient, profile, path, mail,
                                      before_submit=before_submit, page_text=page_text)


def apply_site(job, profile, pdf, *, before_submit=lambda: None):
    return site_delivery.apply_site(job, profile, pdf, before_submit=before_submit,
                                    public_url=public_url, profile_dir=ROOT/"data/网申浏览器")
