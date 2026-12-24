"""Configured entry points for the workbench and existing automation scripts.

Keep local file roots and the replaceable model and network dependencies here.
The underlying services have no dependency on Flask or the queue database.
"""
import os
from pathlib import Path
import smtplib
import subprocess

from job_catalog.runtime import ROOT
import material_library
from matcher_bridge import export_review, tailor_job, run_matcher, save_json
from matcher_evidence import collect_evidence
from job_services import archive, email_delivery, resumes, site_delivery
from job_services.archive import digest, write_submission
from job_services.channels import page_text, public_url, recruiting_email, route, verify_identity
from job_services.codex import codex_json, find_codex, windows_codex_install
from job_services.email_delivery import mail_contents
from job_services.errors import NeedsInput, Uncertain
from job_services.site_delivery import submit_form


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
