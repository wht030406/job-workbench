"""Background operations for the single-user local workbench."""
import hashlib
import ipaddress
import json
import os
import re
import shutil
import smtplib
import socket
import ssl
import subprocess
import uuid
from email.message import EmailMessage
from email.utils import make_msgid
from pathlib import Path
from datetime import datetime
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

from sources import ROOT
from matcher_bridge import export_review, tailor_job, run_matcher, save_json
from matcher_evidence import collect_evidence
import material_library

PERSONAL = ROOT / "个人材料"
OUTPUT = ROOT / "投递材料"
DOC_PY = Path(os.environ.get("WORKBENCH_DOC_PYTHON",
    Path.home()/".cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe"))


class NeedsInput(Exception):
    pass


class Uncertain(Exception):
    """An external submission may already have reached its destination."""


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def archive_submission(job, item, folder):
    body = (folder/"resume.pdf").read_bytes()
    if hashlib.sha256(body).hexdigest() != item["version"]:
        raise NeedsInput("归档时发现 PDF 已改变，请重新预览。")
    archive = OUTPUT / "投递归档" / job["code"] / uuid.uuid4().hex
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


def materials():
    return list(material_library.originals())


def windows_codex_install():
    """Resolve the current user's Store package after installs or updates."""
    shell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        result = subprocess.run(
            [str(shell), "-NoProfile", "-NonInteractive", "-Command",
             "[Console]::OutputEncoding=[Text.UTF8Encoding]::new(); "
             "(Get-AppxPackage -Name OpenAI.Codex -ErrorAction Stop).InstallLocation"],
            stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8-sig",
            timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=True)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None
    package = Path(result.stdout.strip())
    if package.is_absolute():
        return package / "app/resources/codex.exe"


def find_codex():
    runtime = Path(os.environ.get("CODEX_APP_RUNTIME_CLI_PATH", ""))
    if runtime.is_absolute() and runtime.is_file():
        return str(runtime)
    if os.name == "nt":
        # Python 3.11's which() prepends the working directory on Windows.
        for directory in os.get_exec_path():
            path = Path(directory.strip('"'))
            if path.is_absolute():
                for name in ("codex.exe", "codex.cmd", "codex.bat"):
                    if (path / name).is_file():
                        return str(path / name)
        bundled = windows_codex_install()
        if bundled and bundled.is_file():
            return str(bundled)
    else:
        exe = shutil.which("codex")
        if exe:
            return exe
    raise NeedsInput("未找到 Codex CLI。请检查 Codex 桌面应用是否已安装，或将 codex 加入 PATH 后重启工作台。")


def codex_json(prompt, folder):
    exe = find_codex()
    output = folder / ("response-"+uuid.uuid4().hex+".json")
    env = {k:v for k,v in os.environ.items() if k not in ("OPENAI_API_KEY","CODEX_API_KEY")}
    result = subprocess.run([exe,"exec","--ephemeral","--ignore-user-config","--skip-git-repo-check",
                             "--sandbox","read-only","-C",str(folder),"-o",str(output),"-"],
                            input=prompt,encoding="utf-8",errors="replace",capture_output=True,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),
                            env={**env,"PYTHONUTF8":"1"},timeout=600)
    if result.returncode or not output.is_file():
        raise NeedsInput("Codex 执行未完成，请检查当前 ChatGPT 登录、网络和额度，再重新生成。")
    raw = output.read_text(encoding="utf-8-sig").strip()
    if raw.startswith(chr(96)*3):
        raw = raw.partition("\n")[2].removesuffix(chr(96)*3).strip()
    return json.loads(raw)


def make_resume(job,template=None,progress=lambda message, milestone: None):
    if not job.get("description","").strip():
        raise NeedsInput("来源未提供岗位正文，请从招聘原文补充岗位描述。")
    directory = OUTPUT / job["code"] / uuid.uuid4().hex
    directory.mkdir(parents=True)
    master_path = PERSONAL / "master.json"
    progress("正在整理个人经历与岗位要求", 3)
    if master_path.is_file():
        master = json.loads(master_path.read_text(encoding="utf-8-sig"))
        import resume_fast
        base = resume_fast.load_base(master, job)
        if base:
            return resume_fast.generate(job, directory, base, master, codex_json, DOC_PY, template, progress)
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
        evidence = collect_evidence(job, files, directory, codex_json, DOC_PY)
    fit_feedback = ""
    for attempt in range(2):
        progress("正在按页数要求精简简历" if attempt else "正在为这个岗位选择经历、撰写底稿", 93 if attempt else 5)
        resume = tailor_job(job, directory, evidence, codex_json, fit_feedback, progress=progress)
        progress("正在排版并导出 Word、PDF 和预览图", 92)
        export_review(directory, resume, DOC_PY, template=template)
        pages = json.loads((directory/"check.json").read_text(encoding="utf-8"))["page_count"]
        if pages == 2:
            break
        if attempt:
            raise NeedsInput(f"调整后 PDF 为 {pages} 页，请切换模板或调整选材。")
        fit_feedback = (f"上版实际导出 {pages} 页。请对照母版逐项保留正式经历，必须完整两页。"
                        "重点经历保留方法与结果，其余压成短句，合并同源成果、删去重复背景。上一版如下："
                        + json.dumps(resume, ensure_ascii=False))
        directory = OUTPUT / job["code"] / uuid.uuid4().hex
        directory.mkdir(parents=True)
    progress("正在检查最终 PDF", 98)
    parse_report = run_matcher("parse_check_file", store=directory/"matcher-db", file_path=str(directory/"resume.pdf"))
    save_json(directory/"matcher-parse.json", parse_report)
    return directory


def recruiting_email(text):
    # Only a positive application instruction with an adjacent address qualifies.
    pattern = (r"(?:简历(?:请)?(?:投递至|发送至|投至|请发至)|(?:申请|投递|招聘)邮箱|"
               r"(?:send|email|submit)\s+(?:your\s+)?(?:cv|resume|application)\s+to)"
               r"\s*[:：]?\s*([a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,})")
    addresses = set(re.findall(pattern,text or "",re.I))
    return addresses.pop() if len(addresses)==1 else ""


def route(job):
    host = (urlsplit(job["url"]).hostname or "").lower()
    if host.endswith(".jobsdb.com") or host.endswith(".indeed.com"):
        return "原文办理",""
    address = recruiting_email(job.get("description",""))
    if address:
        return "招聘邮箱",address
    if host.endswith(".zhiye.com"):
        return "北森网申",""
    return "原文办理",""


def public_url(url):
    u = urlsplit(url)
    if u.scheme!="https" or not u.hostname or u.username or u.password or u.port not in (None,443):
        raise NeedsInput("需通过 HTTPS 招聘原文核验。")
    if any(not ipaddress.ip_address(addr[4][0]).is_global for addr in socket.getaddrinfo(u.hostname,443)):
        raise NeedsInput("招聘链接未指向公开站点。")


def page_text(url):
    for _ in range(5):
        public_url(url)
        with requests.get(url,timeout=(6,15),allow_redirects=False,stream=True) as r:
            if r.is_redirect:
                url = urljoin(url,r.headers["Location"])
                continue
            r.raise_for_status()
            buf = bytearray()
            for part in r.iter_content(16384):
                buf.extend(part)
                if len(buf)>3_000_000:
                    raise NeedsInput("招聘网页过大，请打开原文核验。")
            return BeautifulSoup(bytes(buf),"html.parser").get_text(" ",strip=True)
    raise NeedsInput("招聘页面重定向次数过多。")


def verify_identity(text,job):
    clean = lambda s: re.sub(r"\s+","",s).casefold()
    content = clean(text)
    if any(clean(job[k]) not in content or not job[k] for k in ("title","company")):
        raise NeedsInput("页面尚未确认对应公司与岗位，请打开原文。")
    if re.search(r"职位已(?:关闭|下线|结束)|岗位已下架|停止接收简历|no longer accepting applications",text,re.I):
        raise NeedsInput("招聘原文显示该岗位已停止接收申请。")


def mail_contents(job,recipient,profile,path,sender):
    msg = EmailMessage()
    name = profile["name"]
    msg["From"],msg["To"] = sender,recipient
    msg["Subject"] = f"应聘 {job['title']} - {name}"
    msg["Message-ID"] = make_msgid()
    msg.set_content(f"您好，\n\n我想申请贵司的{job['title']}岗位，随信附上我的简历。感谢您的审阅。\n\n{name}")
    msg.add_attachment(path.read_bytes(),maintype="application",subtype="pdf",filename=f"{name}-{job['title']}.pdf")
    return msg


def apply_email(job,recipient,profile,path,mail,*,before_submit=lambda: None):
    if not mail:
        raise NeedsInput("请在个人材料页连接本人的 SMTP 发件邮箱。")
    live = page_text(job["url"])
    verify_identity(live,job)
    if recruiting_email(live).casefold()!=recipient.casefold():
        raise NeedsInput("原文当前未能核实同一个简历收件邮箱。")
    msg = mail_contents(job,recipient,profile,path,mail["sender"])
    with smtplib.SMTP_SSL(mail["host"],mail["port"],timeout=25,context=ssl.create_default_context()) as smtp:
        smtp.login(mail["sender"],mail["password"])
        before_submit()
        try:
            refused = smtp.send_message(msg)
        except (OSError,smtplib.SMTPServerDisconnected) as exc:
            raise Uncertain("邮件提交时连接中断，请核查发件记录。") from exc
        if refused:
            raise NeedsInput("邮件服务器拒绝接收，请检查邮箱地址。")
    return "邮件已发送",str(msg["Message-ID"])


def submit_form(page,profile,pdf,*,before_submit=lambda: None):
    form = page.locator("form").filter(has=page.locator('input[type="file"]'))
    if form.count()!=1:
        raise NeedsInput("此网申需要登录或使用专用申请流程，请继续办理。")
    form = form.first
    inputs = form.locator('input:not([type=hidden]),textarea,select')
    for field in inputs.all():
        if field.get_attribute("type")=="file":
            continue
        if not field.is_visible():
            continue
        label = field.evaluate("(e)=>[e.name,e.placeholder,e.getAttribute('aria-label'),...(Array.from(e.labels||[]).map(x=>x.innerText))].join(' ')")
        if re.search("验证码|captcha|短信",label,re.I):
            raise NeedsInput("官网需要身份验证。")
        key = next((k for k,expr in {"email":"邮箱|email","phone":"手机|电话|mobile|phone","name":"姓名|full.?name|real.?name"}.items()
                    if re.search(expr,label,re.I)),None)
        if key and profile.get(key) and field.get_attribute("type") not in ("checkbox","radio"):
            field.fill(str(profile[key]))
    upload = form.locator('input[type=file]')
    if upload.count()!=1:
        raise NeedsInput("官网需要多种附件，请核对后继续办理。")
    upload.set_input_files(str(pdf))
    button = form.get_by_role("button",name=re.compile(r"^(提交申请|确认投递|提交简历|Submit application)$",re.I))
    if button.count()!=1 or not button.is_enabled() or not form.evaluate("f=>f.checkValidity()"):
        raise NeedsInput("官网还需要必填信息或人工确认。")
    before_submit()
    try:
        button.click(timeout=5000)
        receipt = page.get_by_text(re.compile(r"投递成功|申请已提交|简历提交成功|application (?:has been )?submitted",re.I)).first
        receipt.wait_for(timeout=12000)
        return "已提交",receipt.inner_text()[:200]
    except Exception as exc:
        raise Uncertain("已尝试提交，尚未取得官网回执。请核实后再处理。") from exc


def apply_site(job,profile,pdf,*,before_submit=lambda: None):
    from playwright.sync_api import sync_playwright
    public_url(job["url"])
    host = urlsplit(job["url"]).hostname
    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(str(ROOT/"data/网申浏览器"),channel="msedge",headless=False)
        try:
            page = ctx.new_page()
            page.goto(job["url"],wait_until="domcontentloaded",timeout=35000)
            page.get_by_text(job["title"],exact=False).first.wait_for(timeout=12000)
            if urlsplit(page.url).hostname!=host:
                raise NeedsInput("官网跳转至另一个站点，请在原文办理。")
            verify_identity(page.locator("body").inner_text(),job)
            if not page.locator('form input[type=file]').count():
                apply = page.get_by_text(re.compile(r"^(立即申请|立即投递|申请职位)$")).first
                if not apply.count():
                    raise NeedsInput("未识别到可自动操作的申请入口。")
                # This click may be a one-click application on some tenants.
                # Only allow read-only navigation until our own PDF is attached.
                def navigate_only(route):
                    if route.request.method in ("GET","HEAD","OPTIONS"):
                        route.continue_()
                    else:
                        route.abort()
                ctx.route("**/*",navigate_only)
                try:
                    apply.click()
                    try:
                        page.locator('form input[type=file]').first.wait_for(state="attached",timeout=4500)
                    except Exception as exc:
                        raise NeedsInput("该申请入口需要登录、已有网申档案或自定义表单，请点「继续办理」。") from exc
                finally:
                    ctx.unroute("**/*",navigate_only)
            if urlsplit(page.url).hostname!=host:
                raise NeedsInput("需在官网完成登录或授权。")
            return submit_form(page,profile,pdf,before_submit=before_submit)
        finally:
            ctx.close()

