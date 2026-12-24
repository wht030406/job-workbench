"""Preserve the reviewed PDF and write each submission receipt atomically."""
import hashlib
import os
import uuid
from datetime import datetime

from src.resume.matcher_bridge import save_json
from .errors import NeedsInput


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def archive_submission(job, item, folder, *, output):
    body = (folder/"resume.pdf").read_bytes()
    if hashlib.sha256(body).hexdigest() != item["version"]:
        raise NeedsInput("归档时发现 PDF 已改变，请重新预览。")
    archive = output / "投递归档" / job["code"] / uuid.uuid4().hex
    archive.mkdir(parents=True)
    (archive/"resume.pdf").write_bytes(body)
    record = {k:job.get(k,"") for k in ("code","title","company","description","url","channel","recipient")}
    record.update(version=item["version"], template=item["template_id"], source_folder=str(folder),
                  created_at=datetime.now().astimezone().isoformat(timespec="seconds"))
    write_submission(archive, record, "待核实")
    return archive, record


def write_submission(archive, record, status, receipt=""):
    record.update(status=status, receipt=receipt, updated_at=datetime.now().astimezone().isoformat(timespec="seconds"))
    pending = archive/"记录.tmp"
    save_json(pending, record)
    os.replace(pending, archive/"投递记录.json")
