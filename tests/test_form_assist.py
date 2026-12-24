"""Synthetic profiles only. Run python -m tests.test_form_assist --browser for the offline Edge test."""
import json
import sys
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

from src.assistant import form_assist as fa
from src.assistant.form_session import validate_employer

PROFILE={"personalInfo":{"name":"测试同学","phone":"13000000000","email":"test@example.org"},
         "education":[dict(institution="甲大学",degree="电气工程理学硕士（在读）",years="2026.09–2027.09（预计）"),
                      dict(institution="乙大学",degree="光学工程｜工学学士",years="2021.09–2025.06")],
         "workExperience":[dict(company="示例公司",title="研发实习生",years="2025.02–2025.03",description=["光学测量","分析结果"])],
         "personalProjects":[dict(name="模拟项目",role="组长",description=["搭建原型"])],
         "additional":{"technicalSkills":["Python","MATLAB"]}}
URL="https://fixture.zhiye.com/form"

def field(label,heading="",**kwargs):
    return dict(dict(label=label,hint=label,heading=heading,type="text",group=-1,empty=True,
                     form=URL,url=URL,limit=-1),**kwargs)


class MatchingTests(unittest.TestCase):
    def test_dates_and_degrees(self):
        self.assertEqual(fa.dates("2024.01–Present"),["2024-01"])
        self.assertEqual(fa.dates("2024年11月—2025年2月"),["2024-11","2025-02"])
        self.assertEqual(fa.records(PROFILE)["education"][0]["major"],"电气工程")
        self.assertEqual(fa.records({"personalInfo":{},"education":[dict(degree="Master of Science in Engineering")]})["education"][0]["major"],"Engineering")

    def test_rows_and_blocks(self):
        rows=[field("学校","教育经历",group=0,empty=False),field("学校","教育经历",group=1),
              field("专业","教育经历",group=1),field("紧急联系人姓名"),field("email",form="https://example.org/"),
              field("结束时间","工作经历",type="date"),field("学校","教育经历",group=2)]
        fa.plan(rows,PROFILE)
        self.assertEqual([r["value"] for r in rows],["","乙大学","光学工程","","","",""])

    def test_separate_degree_and_level(self):
        rows=[field(k,"教育经历",group=g) for g in (1,2)
              for k in ("学历","学位","入学年份","入学月份")]
        fa.plan(rows,PROFILE)
        self.assertEqual([r["value"] for r in rows],
                         ["硕士研究生","硕士","2026","09","本科","学士","2021","09"])

    def test_map_only_and_offline_fallback(self):
        rows=[field("所在学府"),field("身份证号"),field("姓名",empty=False),field("攻读方向")]
        def fake(prompt,path):
            for s in ("甲大学","测试同学","身份证号","13000000000","test@example.org"):
                self.assertNotIn(s,prompt)
            return {"0":"school","1":"name","2":"name","3":"made up"}
        fa.plan(rows,PROFILE,fake)
        self.assertEqual([r["value"] for r in rows],["甲大学","","",""])
        self.assertTrue(rows[0]["ai"])
        self.assertTrue(fa.plan([field("所在学府")],PROFILE,lambda *_:1/0))

    def test_ambiguous_select_and_exclusion(self):
        rows=[field("学位",type="select",options=["硕士研究生","硕士"])]
        fa.plan(rows,PROFILE)
        self.assertEqual(rows[0]["value"],"")
        with self.assertRaises(ValueError):
            validate_employer({"company":"T-Chef","region":"CN"})

    def test_api_rejects_stale_and_cross_origin(self):
        import workbench as web
        with tempfile.TemporaryDirectory() as tmp,patch.multiple(web,DATA=Path(tmp),STATE=Path(tmp)/"q.sqlite"):
            web.init()
            c=web.app.test_client()
            self.assertEqual(c.post("/api/assist/open",json={}).status_code,403)
            r=c.post("/api/assist/open",json={"code":"CN-00000000000000","version":"x"},
                     headers={"Origin":"http://localhost","X-Workbench":web.TOKEN})
            self.assertEqual(r.status_code,409)
            self.assertIsNone(web.assistant.code)

    def test_active_session_protects_queue(self):
        import workbench as web
        code="CN-00000000000001"
        with tempfile.TemporaryDirectory() as tmp,patch.multiple(web,DATA=Path(tmp),STATE=Path(tmp)/"q.sqlite"), \
                patch.object(web.assistant,"code",code):
            web.init()
            with web.state() as db:
                db.execute("INSERT INTO items(code) VALUES(?)",(code,))
            c=web.app.test_client()
            headers={"Origin":"http://localhost","X-Workbench":web.TOKEN}
            r=c.post("/api/queue/clear",json={"codes":[code]},headers=headers)
            self.assertEqual(r.get_json()["removed"],0)
            self.assertEqual(c.post(f"/api/revision/{code}/old",json={},headers=headers).status_code,409)


FORM="""<!doctype html><meta charset="utf-8"><body>
<form onsubmit="event.preventDefault();window.sent=true">
<label>姓名<input id="name"></label><label>手机<input id="phone"></label>
<label>邮箱<input type="email" value="prior@example.org"></label>
<fieldset><legend>教育经历 1</legend>
<label>学校<input id="school"></label><label>学历<select id="degree"><option value="">请选择</option><option value="m">硕士研究生</option><option value="b">本科</option></select></label>
<label>入学时间<input id="start" type="month"></label></fieldset>
<fieldset><legend>教育经历 2</legend>
<label>学校<input id="school2"></label><label>专业<input id="major"></label></fieldset>
<fieldset><legend>实习经历</legend><input aria-label="公司名称"><input aria-label="职位"><textarea aria-label="工作职责"></textarea></fieldset>
<fieldset><legend>项目经历</legend><input placeholder="项目名称"><input placeholder="项目角色"><textarea aria-label="项目描述"></textarea></fieldset>
<label>验证码<input id="otp"></label><input type=hidden name="email"><input type="checkbox" required>同意声明
<button type="submit">提交申请</button></form>
<form action="https://outside.invalid/"><input aria-label="技能"></form>
</body>"""


def browser_check():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel="msedge",headless=True)
        page=browser.new_page()
        page.route("**/*",lambda route:route.fulfill(body=FORM,content_type="text/html; charset=utf-8"))
        page.goto(URL)
        review=fa.Review(page,PROFILE)
        rows=review.preview()["rows"]
        values=[r["value"] for r in rows if r["value"]]
        assert values==["测试同学","13000000000","甲大学","硕士研究生","2026-09","乙大学","光学工程",
                        "示例公司","研发实习生","光学测量\n分析结果","模拟项目","组长","搭建原型"],values
        page.locator("#phone").fill("previous")
        token=review.token
        indices=[i for i,r in enumerate(rows) if r["value"]]
        report=review.fill(token,indices)
        assert report=={"filled":12,"skipped":1},report
        assert page.locator("#phone").input_value()=="previous"
        assert page.locator("#degree").input_value()=="m"
        assert page.locator("#major").input_value()=="光学工程"
        assert page.locator("#otp").input_value()==""
        assert not page.evaluate("window.sent")
        try:
            review.fill(token,indices)
            raise AssertionError("approval reused")
        except ValueError:
            pass
        page.set_content("""<label>学校<input role="combobox" aria-controls="schools" onclick="setTimeout(()=>document.querySelector('#schools').hidden=false,100)"></label>
             <ul role=listbox><li role=option onclick="window.wrong=true">甲大学</li></ul>
             <ul id="schools" role=listbox hidden><li role=option onclick="document.querySelector('input').value=this.innerText">甲大学</li></ul>
             <input placeholder="攻读方向"><input aria-label="职位">""")
        other=fa.Review(page,PROFILE,lambda *_:{"1":"major"})
        assert other.metas[1]["ai"]
        assert other.fill(other.token,[0,1])=={"filled":2,"skipped":0}
        assert not page.evaluate("window.wrong")
        print("Offline Edge: 12 confirmed, 1 user edit preserved, 2 second-page fields confirmed, no submission.")
        browser.close()


def workbench_check():
    """Run the UI and the assistant in separate offline browsers with a temporary database."""
    import threading
    from contextlib import closing
    from playwright.sync_api import sync_playwright, BrowserType, expect
    from werkzeug.serving import make_server
    import workbench as web

    code="CN-00000000000001"
    job=dict(code=code,active=True,title="测试实习",company="示例招聘",region="CN",
             channel="北森网申",url=URL,deadline="",description="test")
    launch=BrowserType.launch_persistent_context
    def offline(self,*args,**kwargs):
        ctx=launch(self,str(root/"offline-profile"),channel="msedge",headless=True)
        ctx.route("**/*",lambda r:r.fulfill(body=FORM.replace("<body>","<body><h1>测试实习</h1>示例招聘"),
                                           content_type="text/html; charset=utf-8"))
        return ctx

    with tempfile.TemporaryDirectory() as tmp, patch.object(BrowserType,"launch_persistent_context",offline), \
            patch.object(web,"get_job",return_value=job),patch.object(web.tasks,"public_url"), \
            patch.object(web.tasks,"OUTPUT",Path(tmp)),patch.multiple(web,DATA=Path(tmp),STATE=Path(tmp)/"queue.sqlite"):
        root=Path(tmp)
        web.init()
        with closing(web.connect_jobs(root)) as db,db:
            db.execute("INSERT INTO jobs(code,title,company,url,active) VALUES(?,?,?,?,0)",
                       (code,job["title"],job["company"],URL))
        pdf=root/"resume.pdf"
        pdf.write_bytes(b"fixture")
        (root/"岗位版.json").write_text(json.dumps(PROFILE),encoding="utf8")
        with web.state() as db:
            db.execute("""INSERT INTO items(code,status,version,folder,target_url,channel,resume_engine)
                          VALUES(?,'可预览',?,?,?,'北森网申','Resume Matcher')""",
                       (code,web.tasks.digest(pdf),tmp,URL))
        server=make_server("127.0.0.1",0,web.app,threaded=True)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            with sync_playwright() as pw:
                browser=pw.chromium.launch(channel="msedge")
                page=browser.new_page()
                errors=[]
                page.on("pageerror",lambda e:errors.append(str(e)))
                page.goto(f"http://127.0.0.1:{server.server_port}/#queue")
                page.locator("[data-assist]").click(timeout=6000)
                expect(page.locator("#assistStatus")).to_contain_text("已连接",timeout=12000)
                page.locator("#scanAssist").click()
                expect(page.locator("#assistStatus")).to_contain_text("可填 13 项")
                page.locator("#assistFields select").first.select_option(label="教育 2")
                page.locator("#applyAssist").click()
                expect(page.locator("#assistStatus")).to_contain_text("已填并验证 13 项",timeout=12000)
                value=web.assistant.worker.submit(lambda:web.assistant.ctx.pages[-1].locator("#school").input_value()).result()
                assert value=="乙大学",value
                page.on("dialog",lambda d:d.accept())
                page.locator("#endAssist").click()
                expect(page.locator("#assistDialog")).not_to_be_visible()
                assert not errors,errors
                assert not web.assistant.code
                browser.close()
                print("Workbench integration passed: review, switch education, fill, read back, close.")
        finally:
            web.assistant.worker.submit(web.assistant.close).result()
            server.shutdown()
if __name__=="__main__":
    if "--browser" in sys.argv:
        browser_check()
        workbench_check()
    else:
        unittest.main()
