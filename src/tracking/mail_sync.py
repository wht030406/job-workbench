"""Read-only IMAP intake for job mail. Credentials live in memory only.

Only headers and the plain-text body are parsed: no attachments are opened, no
links are followed, no replies are sent. Inferences are recorded as unconfirmed
candidate events and never touch items.status directly.
"""
import hashlib
import imaplib
import re
from email import policy
from email.parser import BytesParser
from email.utils import parsedate_to_datetime

from src.tracking.timeline import record_event, utcnow

CONFIG = {}
MAX_MAILS = 60
MAX_BODY = 20000
CODES = re.compile(r"(?:CN|HK)-[A-F0-9]{14}")
HOST = re.compile(r"^[A-Za-z0-9.-]+$")
NOTICE = "关键词启发式辅助；文本相似不证明事实，需由用户核对原文后确认。"

# Ordered so that a concrete interview invite wins over a generic progress note.
RULES = (
    ("面试", r"面试|interview|面谈|视频面|技术面|hr面|面试官", 0.82),
    ("笔试", r"笔试|在线测评|online assessment|coding test|written test", 0.78),
    ("测评", r"测评|性格测试|assessment|测评链接", 0.62),
    ("补材料", r"补充材料|补交|请提供|上传.*?(?:成绩单|证明)|additional (?:documents|information)", 0.6),
    ("offer", r"offer|录用通知|录取通知|聘用意向", 0.8),
    ("拒信", r"感谢.*(?:申请|参与).{0,30}(?:未能|暂不|不予)|未通过|很遗憾|unfortunately|not (?:be )?moving forward", 0.75),
    ("进度变更", r"申请(?:状态|进展)|已(?:收到|查看|进入)|shortlist|next stage|application (?:status|update)", 0.55),
)
TIME_HINT = re.compile(
    r"(20\d{2}[-/年]\d{1,2}[-/月]\d{1,2}|\d{1,2}月\d{1,2}日|"
    r"(?:上午|下午|晚上)?\s*\d{1,2}[:：时]\d{2}|周[一二三四五六日天])")


def configure(data):
    host = str(data.get("host") or "").strip()
    user = str(data.get("user") or "").strip()
    password = str(data.get("password") or "")
    folder = str(data.get("folder") or "INBOX").strip()
    try:
        port = int(data.get("port") or 993)
    except (TypeError, ValueError):
        raise ValueError("端口需为整数")
    if not HOST.fullmatch(host) or not user or not password or not 1 <= port <= 65535 or not folder:
        raise ValueError("请填写 IMAP 服务器、端口、账号、授权码与文件夹")
    CONFIG.clear()
    CONFIG.update(host=host, port=port, user=user, password=password, folder=folder)
    return True


def clear():
    CONFIG.clear()


def connected():
    return bool(CONFIG)


def parse_message(raw):
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    body = ""
    for part in msg.walk():
        if part.is_multipart() or part.get_content_type() != "text/plain":
            continue
        try:
            body = part.get_content()[:MAX_BODY]
        except (LookupError, UnicodeError, ValueError):
            body = str(part.get_payload(decode=True) or "")[:MAX_BODY]
        break
    references = " ".join(str(msg.get(name) or "") for name in ("In-Reply-To", "References"))
    return dict(message_id=str(msg.get("Message-ID") or "").strip(), references=references.strip(),
                subject=str(msg.get("Subject") or ""), sender=str(msg.get("From") or ""),
                date=str(msg.get("Date") or ""), body=body)


def classify(subject, body):
    """Keyword suggestions only; every item stays unconfirmed."""
    text = (str(subject or "") + "\n" + str(body or ""))[:MAX_BODY]
    found = []
    for kind, pattern, confidence in RULES:
        match = re.search(pattern, text, re.I)
        if not match:
            continue
        start, end = max(0, match.start() - 60), min(len(text), match.end() + 90)
        quote = " ".join(text[start:end].split())
        time_match = TIME_HINT.search(quote) or TIME_HINT.search(text)
        found.append(dict(kind=kind, confidence=confidence + (0.08 if time_match else 0),
                          quote=quote[:240], when_text=time_match.group(0) if time_match else "",
                          subject=str(subject or "")[:200]))
    return found


def link_job(candidate, subject, body, items):
    """Prefer the RFC message id, then an explicit code, then a company name."""
    text = str(subject or "") + "\n" + str(body or "")
    for item in items:
        if item.get("receipt") and item["receipt"] in (candidate.get("references") or ""):
            return item["code"], "回执 Message-ID"
    code = CODES.search(text)
    if code and any(i["code"] == code.group(0) for i in items):
        return code.group(0), "岗位编号"
    hits = [i for i in items if i.get("company") and i["company"] in text]
    if len(hits) == 1:
        return hits[0]["code"], "公司名称"
    return "", ""


def _imap_client():
    client = imaplib.IMAP4_SSL(CONFIG["host"], CONFIG["port"], timeout=25)
    client.login(CONFIG["user"], CONFIG["password"])
    client.select(CONFIG["folder"], readonly=True)
    return client


def fetch(connector=None, limit=MAX_MAILS):
    """Return parsed messages. connector allows offline tests and never sends mail."""
    client = connector() if connector else _imap_client()
    try:
        status, data = client.search(None, "ALL")
        if status != "OK":
            raise ValueError("邮箱检索失败")
        ids = (data[0] or b"").split()[-limit:]
        messages = []
        for mid in ids:
            status, parts = client.fetch(mid, "(RFC822)")
            if status != "OK" or not parts or not parts[0]:
                continue
            raw = parts[0][1] if isinstance(parts[0], tuple) else parts[0]
            messages.append(parse_message(raw))
        return messages
    finally:
        try:
            client.close()
        except Exception:
            pass
        try:
            client.logout()
        except Exception:
            pass


def sync(db, items, *, connector=None, limit=MAX_MAILS):
    """Store deduplicated, unconfirmed candidate events. No status writes."""
    if not connected() and connector is None:
        return dict(added=0, status="not-configured")
    messages = fetch(connector=connector, limit=limit)
    rows = list(items)
    added = 0
    for message in messages:
        for candidate in classify(message["subject"], message["body"]):
            content = {**candidate, **{key: message[key] for key in ("message_id", "references", "sender", "date")}}
            code, basis = link_job(content, message["subject"], message["body"], rows)
            content.update(code=code, link_basis=basis, notice=NOTICE, confirmed=False)
            seed = (message["message_id"] or hashlib.sha256(
                (message["subject"] + message["date"]).encode()).hexdigest()) + "|" + candidate["kind"]
            added += record_event(db, "mail", f"{candidate['kind']} · {candidate['subject'][:60]}",
                                  code=code or None, source="mail", confidence=min(1.0, candidate["confidence"]),
                                  needs_review=True, dedupe_key="mail:" + hashlib.sha256(seed.encode()).hexdigest()[:32],
                                  payload=content)
    db.execute("INSERT OR REPLACE INTO preferences(key,value) VALUES('mail_last_sync',?)", (utcnow(),))
    return dict(added=added, status="ok", messages=len(messages))


def make_handler(state_path, items_provider):
    """Phase 0 dispatcher handler; in-memory config means no disk credentials."""
    import sqlite3
    from contextlib import closing

    def mail(task):
        with closing(sqlite3.connect(str(state_path()), timeout=30)) as db:
            db.row_factory = sqlite3.Row
            with db:
                result = sync(db, items_provider())
            return f"added={result['added']},status={result['status']}"
    return mail
