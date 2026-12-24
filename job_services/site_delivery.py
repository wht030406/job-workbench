"""Submit a previously approved PDF on a verified employer site."""
import re
from urllib.parse import urlsplit

from .channels import verify_identity
from .errors import NeedsInput, Uncertain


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


def apply_site(job,profile,pdf,*,before_submit,public_url,profile_dir):
    from playwright.sync_api import sync_playwright
    public_url(job["url"])
    host = urlsplit(job["url"]).hostname
    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(str(profile_dir),channel="msedge",headless=False)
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
