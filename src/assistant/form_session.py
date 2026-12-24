"""A single supervised Playwright tab group, kept alive between workbench requests."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit
import json
import re
import secrets

from playwright.sync_api import sync_playwright, Error as BrowserError

from src.assistant import form_assist as forms
from src.application import workbench_tasks as tasks


def validate_employer(job):
    names=" ".join(str(job.get(k) or "") for k in ("company","description","title"))
    if re.search(r"仟弈|t[\s-]*chef",names,re.I) or (
            job["region"] in ("CN","大陆") and re.search(r"智谷天厨|弋图科技",names)):
        raise ValueError("该招聘主体在排除名单中，无法开启填表。")


def verified_resume(row,job):
    validate_employer(job)
    target=job.get("official",job["url"])
    host=urlsplit(target).hostname or ""
    if (row["target_url"]!=target or row["channel"]!="北森网申" or job["channel"]!=row["channel"]
            or not host.endswith(".zhiye.com")):
        raise ValueError("当前仅支持已核对的北森网申入口。")
    folder=Path(row["folder"]).resolve()
    if (not folder.is_relative_to(tasks.OUTPUT.resolve()) or row["template_id"]=="uploaded-pdf"
            or not (folder/"岗位版.json").is_file() or not (folder/"resume.pdf").is_file()
            or tasks.digest(folder/"resume.pdf")!=row["version"]):
        raise ValueError("简历已变更或缺少结构化内容，请重新生成。")
    return target,json.loads((folder/"岗位版.json").read_text(encoding="utf-8"))


class Assistant:
    def __init__(self):
        self.worker=ThreadPoolExecutor(max_workers=1,thread_name_prefix="form-assist")
        self.code=self.version=None
        self.session=None
        self.pw=self.ctx=self.review=None

    def close(self):
        try:
            if self.ctx:
                self.ctx.close()
        finally:
            try:
                if self.pw:
                    self.pw.stop()
            finally:
                self.pw=self.ctx=self.code=self.version=self.session=self.review=None

    def refresh(self):
        if self.ctx:
            try:
                # Pump pending page-open/close events on the owning thread.
                if self.ctx.pages:
                    self.ctx.pages[0].wait_for_timeout(1)
            except BrowserError:
                pass
            if not self.ctx.pages:
                self.close()

    def start(self,job,url):
        tasks.public_url(url)
        self.pw=sync_playwright().start()
        try:
            self.ctx=self.pw.chromium.launch_persistent_context(
                str(tasks.ROOT/"data/辅助填表浏览器"),channel="msedge",headless=False)
            page=self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
            page.goto(url,wait_until="domcontentloaded",timeout=35000)
            if forms.origin(page.url)!=forms.origin(url):
                raise ValueError("官网发生跨站跳转，请在原文办理。")
            page.get_by_text(job["title"],exact=False).first.wait_for(timeout=12000)
            text=page.locator("body").inner_text(timeout=3000)
            tasks.verify_identity(text,job)
            validate_employer({**job,"description":text})
            self.session=secrets.token_urlsafe(18)
            self.code=job["code"]
            return self.session
        except Exception:
            self.close()
            raise

    def command(self,action,body,load):
        try:
            if action=="close":
                if not self.session or body.get("session")!=self.session:
                    raise ValueError("会话已变化，请重新打开智能填表。")
                self.close()
                return {"closed":True}
            self.refresh()
            if action=="open" and not self.ctx:
                # Reserve before loading the queue so a concurrent batch cannot submit this job.
                self.code=body.get("code")
                try:
                    row,job=load(body)
                    url,_=verified_resume(row,job)
                    self.version=row["version"]
                    return {"session":self.start(job,url),"site":urlsplit(url).hostname}
                except Exception:
                    self.close()
                    raise
            if action=="open" and self.code!=body.get("code"):
                raise ValueError("请先结束另一岗位的智能填表。")
            row,job=load(body)
            url,resume=verified_resume(row,job)
            if self.version!=row["version"]:
                raise ValueError("简历版本已变化，请关闭当前会话后重新打开。")
            if action=="open":
                return {"session":self.session,"site":urlsplit(url).hostname}
            if self.code!=job["code"] or not self.session or body.get("session")!=self.session:
                raise ValueError("会话失效，请重新打开智能填表。")
            page=self.ctx.pages[-1]
            if forms.origin(page.url)!=forms.origin(url):
                raise ValueError("当前标签页已离开原招聘站点。请完成登录并返回同一站点。")
            if action=="scan":
                self.review=None
                ask=tasks.codex_json if body.get("ai") is True else None
                self.review=forms.Review(page,resume,ask)
                return self.review.preview()
            if action=="fill" and self.review and self.review.page==page:
                return self.review.fill(body.get("token"),body.get("indices"),body.get("choices"))
            raise ValueError("请重新识别当前页面。")
        except BrowserError as exc:
            raise ValueError("无法读取网申窗口。请核对官网页面或重新开启智能填表。") from exc
