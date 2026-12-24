"""SMTP delivery with an explicit boundary before the external side effect."""
from email.message import EmailMessage
from email.utils import make_msgid
import smtplib
import ssl

from .channels import verify_identity, recruiting_email
from .errors import NeedsInput, Uncertain


def mail_contents(job,recipient,profile,path,sender):
    msg = EmailMessage()
    name = profile["name"]
    msg["From"],msg["To"] = sender,recipient
    msg["Subject"] = f"应聘 {job['title']} - {name}"
    msg["Message-ID"] = make_msgid()
    msg.set_content(f"您好，\n\n我想申请贵司的{job['title']}岗位，随信附上我的简历。感谢您的审阅。\n\n{name}")
    msg.add_attachment(path.read_bytes(),maintype="application",subtype="pdf",filename=f"{name}-{job['title']}.pdf")
    return msg


def apply_email(job,recipient,profile,path,mail,*,before_submit,page_text):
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
