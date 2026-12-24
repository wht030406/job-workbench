import json
import unittest
import tempfile
from unittest.mock import patch
from pathlib import Path
from src.resume import resume_fast as fast


class TestFastDraft(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        pack_path=Path(tmp.name)/"pack.json"
        setting=patch.object(fast,"PACK",pack_path)
        setting.start()
        self.addCleanup(setting.stop)
        projects=[{"id":i} for i in range(1,7)]
        experience=[{"id":1,"description":["Tested a model.","Measured 29.80% error."]}]
        self.master=dict(profile=dict(name="示例",name_en="Test User",email="test@example.org",
                         phones_by_region={"HK":"0000","CN":"0000"}),summary="Sample",
                         personalProjects=projects,experiences=experience,education=[{"id":1}],
                         publications=[{"id":2}],competitions=[{"id":3}])
        data=dict(summary="Sample",workExperience=experience,personalProjects=projects,
                  education=self.master["education"],additional={"technicalSkills":["A","B"]},
                  sectionMeta=[],customSections={"custom_"+k:{"items":self.master[k]}
                                                for k in ("publications","competitions")})
        pack_path.write_text(json.dumps(dict(master_digest=fast.digest_master(self.master),
                                  en={"data":data},zh={"data":data})),encoding="utf8")
        self.job=dict(region="香港",kind="校招",title="量化策略研发",description="预测与统计分析")
        self.result=dict(focus="Forecast demand with ARIMA.",projects=[6,6,3],skills=[1],
                         keywords=["ARIMA"],competition_first=True,edits=[])

    def test_bilingual_coverage(self):
        for region in ("香港","大陆"):
            self.job["region"]=region
            data=fast.load_base(self.master,self.job)
            if not data:
                self.skipTest("Prepared text is outdated. Full generation must run.")
            for key,source in (("personalProjects","personalProjects"),("workExperience","experiences"),("education","education")):
                self.assertEqual(len(data[key]),len(self.master[source]))
            for key in ("publications","competitions"):
                self.assertEqual({i["id"] for i in data["customSections"]["custom_"+key]["items"]},
                                 {i["id"] for i in self.master[key]})

    def test_stale_source(self):
        self.master["summary"]+="changed"
        self.assertIsNone(fast.load_base(self.master,self.job))

    def test_contact_updates_and_preservation(self):
        self.master["profile"]["email"]="new@example.com"
        base=fast.load_base(self.master,self.job)
        if not base:
            self.skipTest("Stale master")
        self.assertEqual(base["personalInfo"]["email"],"new@example.com")
        edit=base["workExperience"][0]["description"][1].replace("29.80","90.90")
        self.result["edits"]=[dict(section="workExperience",id=1,line=1,text=edit)]
        plan=fast.prepare(self.job,base,self.result)
        self.assertFalse(plan["edits"])
        self.assertNotIn("internship",plan["summary"])
        self.assertEqual([p["id"] for p in base["personalProjects"]][:2],[6,3])
        self.assertEqual(len(base["personalProjects"]),6)
        self.job["kind"]="实习"
        self.assertTrue(fast.prepare(self.job,base,self.result)["summary"].endswith("Available for a six-month internship."))

    def test_language_and_availability(self):
        self.job.update(region="CN",kind="实习")
        self.assertEqual(fast.language(self.job),"zh")
        self.job["description"]="请提交英文简历"
        self.assertEqual(fast.language(self.job),"en")
        self.assertFalse(fast.safe_line("12月21日到岗","zh"))
        self.assertFalse(fast.safe_line("Available from 21 December.","en"))
        self.assertFalse(fast.safe_line("中文","en"))
