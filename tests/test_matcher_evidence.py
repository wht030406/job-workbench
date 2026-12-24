"""Regression cases for retrieving original evidence across unrelated project names."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

from src.resume.matcher_evidence import collect_evidence, reference, representative_priority


class EvidenceBreadthTests(unittest.TestCase):
    def test_project_overview_prefers_results_to_proposal_or_award(self):
        self.assertGreater(representative_priority(Path("论文/终稿论文.pdf")),
                           representative_priority(Path("论文/开题报告.pdf")))
        self.assertGreater(representative_priority(Path("会议论文/提交最终版/6450.pdf")),
                           representative_priority(Path("Best Poster Presentation.pdf")))

    def test_distinct_project_and_its_results_survive_a_narrow_jd(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            primary = root / "项目材料" / "camera"
            primary.mkdir(parents=True)
            for number in range(13):
                (primary / f"{number}.txt").write_text("camera measurement", encoding="utf-8")
            other = root / "硕士课程项目" / "controls"
            other.mkdir(parents=True)
            report = other / "final report.txt"
            report.write_text("TASK " + "sample " * 1500 + "RESULT verified response", encoding="utf-8")
            ref = other / "reference.txt"
            ref.write_text("external author's example", encoding="utf-8")

            def narrow_selection(prompt, directory):
                files = [int(line.split()[0]) for line in prompt.splitlines()
                         if line.split() and line.split()[0].isdigit() and "/camera/" in line.replace("\\","/")]
                return {"files":files[:12], "terms":["camera"]}

            evidence = collect_evidence({"description":"camera"}, root.rglob("*.txt"),
                                        root, narrow_selection, sys.executable)
            self.assertIn("RESULT verified response", evidence[reference(report)])
            self.assertNotIn(reference(ref), evidence)
            audit = json.loads((root / "材料取证记录.json").read_text(encoding="utf-8"))
            item = next(r for r in audit if r["source"] == reference(report))
            self.assertEqual(item["读取方式"], "补充项目取样")
