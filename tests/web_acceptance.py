"""Local acceptance checks. No real applications or emails are sent."""
import argparse
import json
import tempfile
import threading
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock, patch

from playwright.sync_api import sync_playwright, expect
from werkzeug.serving import make_server
import workbench as web
from src.application import workbench_tasks as tasks
from src.catalog.model import Job
from src.catalog.storage import save


def check_generation(tmp):
    quote="Used Python to compare camera frames."
    master={"profile":{"name":"Fixture Candidate","email":"fixture@example.org"},
            "summary":quote,"additional":{"technicalSkills":["Python"]},
            "publications":[{"id":"camera-paper","description":[quote]}]}
    (tmp/"master.json").write_text(json.dumps(master),encoding="utf-8")
    draft={"resume_data":{"personalInfo":{"name":"Fixture Candidate","email":"fixture@example.org"},
                          "summary":quote,"additional":{"technicalSkills":["Python"]}},
           "keywords":{"keywords":["camera","Python"]},
           "evidence":[{"source":"master.json#publications/camera-paper","claim":quote,"quote":quote}]}
    def fixture_reply(prompt,folder):
        if "事实底稿和岗位关键词" in prompt:
            assert "one-page-job-resume" in prompt and draft["evidence"][0]["source"] in prompt
            return draft
        packet=json.loads(prompt.splitlines()[-1])
        return packet["事实底稿"]
    job=dict(code="fixture",title="Optics intern",company="Fixture",description="Compare camera frames with Python.",region="HK",url="")
    with patch.object(tasks,"PERSONAL",tmp),patch.object(tasks,"OUTPUT",tmp),patch.object(tasks,"codex_json",fixture_reply):
        result=tasks.make_resume(job)
    for file in ("resume.pdf","resume.docx","pages/page-001.png","matcher.json","matcher-parse.json"):
        assert (result/file).is_file()
    assert json.loads((result/"matcher.json").read_text(encoding="utf-8"))["saved"]["resume_id"]
    assert json.loads((result/"check.json").read_text(encoding="utf-8"))["page_count"] == 1
    print("Resume Matcher generation verified",flush=True)


def check_ui(tmp):
    """Exercise all tabs without depending on the operator's local job or document library."""
    with patch.multiple(web, DATA=tmp, STATE=tmp/"ui.sqlite", FACETS=(None, None)), \
            patch.multiple(tasks, PERSONAL=tmp/"personal", OUTPUT=tmp, materials=lambda: []):
        web.init()
        with closing(web.connect_jobs(tmp)) as db, db:
            save(db, [Job("HK", "fixture", str(i), f"测试实习 {i}", "训练样例", "香港",
                          "工程研发", "实习", f"https://example.invalid/{i}", description="Test position")
                      for i in range(30)])
        run_ui(tmp)


def run_ui(tmp):
    server=make_server("127.0.0.1",0,web.app,threaded=True)
    base="http://127.0.0.1:"+str(server.server_port)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    fixture=tmp/"example"/"resume.pdf"
    pages=fixture.parent/"pages"
    pages.mkdir(parents=True)
    try:
        with sync_playwright() as pw:
            browser=pw.chromium.launch(channel="msedge")
            page=browser.new_page(viewport={"width":1440,"height":940})
            page.set_content("<h1>Fixture</h1><h1 style='break-before:page'>Experience</h1>")
            page.pdf(path=str(fixture))
            page.screenshot(path=str(pages/"page-001.png"))
            page.set_content("<h1>Experience</h1>")
            page.screenshot(path=str(pages/"page-002.png"))
            errors=[]
            page.on("pageerror",lambda err:errors.append(str(err)))
            page.goto(base)
            page.wait_for_selector("#detailSelect")
            page.screenshot(path=str(tmp/"desktop.png"))
            page.locator('[data-region="HK"]').click()
            expect(page.locator("#count")).to_have_text("岗位列表　"+format(web.FACETS[1]["groups"]["HK"],","))
            page.locator(".jobrow input").first.check()
            page.wait_for_selector("#tray:not([hidden])")
            page.locator("#next").click()
            expect(page.locator("#page")).to_contain_text("2 /")
            page.reload()
            page.wait_for_selector("#tray:not([hidden])")
            page.locator("#openFilters").click()
            page.locator('input[name="kind"][value="实习"]').check()
            page.get_by_role("button",name="应用筛选").click()
            page.wait_for_selector(".jobrow")
            page.locator('nav [data-tab="queue"]').click()
            expect(page.locator(".queueitem")).to_have_count(1)
            with patch.object(tasks,"PERSONAL",tmp/"empty"),patch.object(tasks,"materials",return_value=[]):
                page.locator("#generate").click()
                page.get_by_text("请在「个人材料」添加旧简历或经历后，重新生成。").wait_for(timeout=20000)
            with web.state() as db:
                code=db.execute("SELECT code FROM items WHERE selected=1").fetchone()[0]
            with patch.object(tasks,"OUTPUT",tmp):
                web.update(code,status="可预览",folder=str(fixture.parent),version=tasks.digest(fixture),note="")
                page.get_by_role("button",name="预览 PDF").click()
                preview=page.locator("#previewBody img").first
                expect(preview).to_be_visible()
                assert preview.evaluate("e=>e.decode().then(()=>e.naturalWidth>0)")
                assert page.request.get(page.locator("#previewBody a").evaluate("a=>a.href")).body()==fixture.read_bytes()
                page.locator("#preview .close").click()
            web.update(code,status="待核实",attempt="local-check",channel="北森网申",resume_engine="Resume Matcher")
            page.locator('nav [data-tab="history"]').click()
            page.get_by_role("button",name="核实投递结果").click()
            expect(page.locator("#resolveDialog")).to_be_visible()
            page.locator("#resolveDialog .close").last.click()
            page.get_by_role("button",name="核实投递结果").click()
            with patch.object(web.pool,"submit") as executor:
                page.locator("#markMissing").click()
                expect(page.locator("#historyRows .queueitem")).to_have_count(0)
                page.locator('nav [data-tab="queue"]').click()
                expect(page.locator("#qrows .status")).to_have_text("可预览")
                executor.assert_not_called()
            page.locator('nav [data-tab="profile"]').click()
            page.locator("#mailStatus").wait_for()
            page.locator('nav [data-tab="rules"]').click()
            expect(page.locator("#reminderRows")).to_contain_text("暂无截止日提醒")
            page.locator('nav [data-tab="mailflow"]').click()
            expect(page.locator("#mailboxStatus")).to_contain_text("未连接")
            page.locator('nav [data-tab="progress"]').click()
            expect(page.locator("#progressRows")).to_contain_text(code)
            page.locator('nav [data-tab="queue"]').click()
            page.locator("#qrows [data-timeline]").click()
            expect(page.locator("#timelineBody li").first).to_be_visible()
            page.locator("#timeline .close").click()
            page.locator('nav [data-tab="browse"]').click()
            page.set_viewport_size({"width":390,"height":844})
            page.locator(".rowtitle").first.click()
            page.wait_for_selector(".back:visible")
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
            page.locator(".back").click()
            page.screenshot(path=str(tmp/"mobile.png"))
            assert not errors,errors
            local_form="""<form onsubmit="event.preventDefault();this.replaceWith('申请已提交')">
                <label>姓名<input name="realname" required></label><input type="file" required>
                <button>提交申请</button></form>"""
            page.goto("about:blank")
            page.set_content(local_form)
            status,_=tasks.submit_form(page,{"name":"测试用户"},fixture)
            assert status=="已提交"
            page.set_content(local_form.replace('姓名','验证码'))
            try:
                tasks.submit_form(page,{},fixture)
                raise AssertionError("verification form must pause")
            except tasks.NeedsInput:
                pass
            browser.close()
        job={"company":"Example Ltd","title":"Assistant","url":"https://jobs.example.org/123"}
        live="Example Ltd · Assistant · 请将简历发送至 jobs@example.org"
        mock=MagicMock()
        smtp=mock.return_value.__enter__.return_value
        smtp.send_message.return_value={}
        with patch.object(tasks,"page_text",return_value=live),patch.object(tasks.smtplib,"SMTP_SSL",mock):
            status,receipt=tasks.apply_email(job,"jobs@example.org",{"name":"Test"},fixture,
                {"host":"smtp.example.org","port":465,"sender":"me@example.org","password":"test"})
            msg=smtp.send_message.call_args.args[0]
            assert status=="邮件已发送" and msg["Message-ID"]==receipt
            assert list(msg.iter_attachments())[0].get_payload(decode=True)==fixture.read_bytes()
        client=web.app.test_client()
        assert client.post("/api/select",json={}).status_code==403
        code="CN-EAF90682D22054"
        with web.state() as db:
            db.execute("INSERT OR REPLACE INTO items(code,selected,status,version,channel) VALUES(?,1,'可预览','v1','北森网申')",(code,))
        headers={"Origin":"http://localhost","X-Workbench":web.TOKEN}
        with patch.object(web.pool,"submit"):
            def submit(version):
                return client.post("/api/batch/submit",json={"items":{code:version}},headers=headers).json["queued"]
            assert submit("v1")==0  # Rejected legacy drafts remain accessible for comparison.
            web.update(code,resume_engine="Resume Matcher")
            assert submit("old")==0 and submit("v1")==1 and submit("v1")==0
        web.init()
        with web.state() as db:
            assert db.execute("SELECT status FROM items WHERE code=?",(code,)).fetchone()[0]=="需处理"
        print("Desktop/mobile, filters, selection, forms, mock mail, version lock and recovery passed.",flush=True)
    finally:
        server.shutdown()
        server.server_close()


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("case",choices=["ui","generation"])
    args=parser.parse_args()
    destination=Path(tempfile.mkdtemp(prefix="job-workbench-"))
    print(destination,flush=True)
    (check_ui if args.case=="ui" else check_generation)(destination)

