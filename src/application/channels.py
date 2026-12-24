"""Determine the application channel and check employer and posting identity."""
import ipaddress
import re
import socket
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup

from .errors import NeedsInput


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
