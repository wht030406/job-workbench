"""Offline coverage for the catalogue and its legacy entry points."""
from contextlib import redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import jobs
import sources
from src.catalog import model, storage


class CatalogueTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.db = jobs.connect(self.folder)
        self.addCleanup(self.db.close)
        self.job = sources.Job(
            "CN", "fixture", "alpha", "电气实习生", "测试单位", "深圳", "工程研发", "实习",
            "https://example.invalid/alpha", observed=jobs.DAY, degree="本科",
        )

    def test_legacy_imports_and_paths(self):
        self.assertIs(jobs.connect, storage.connect)
        self.assertIs(jobs.Job, model.Job)
        self.assertIs(sources.Job, model.Job)
        self.assertEqual(jobs.ROOT, Path(__file__).resolve().parents[1])
        self.assertEqual(sources.ROOT, jobs.ROOT)
        self.assertEqual(jobs.DATA, jobs.ROOT / "data")

    def test_merge_and_reobserve_preserve_id_sources_and_text(self):
        other = replace(self.job, source="second", ref="beta", description="工程测试",
                        url=self.job.url + "/?utm_source=second#top")
        jobs.save(self.db, [self.job, other, self.job])
        rows = list(jobs.search(self.db, {}))
        self.assertEqual([row["code"] for row in rows], ["CN-C55E9DC74F5E0E"])
        detail = jobs.detail(self.db, rows[0]["code"].lower(), fetch_missing=False)
        self.assertEqual(detail["description"], "工程测试")
        self.assertEqual([s["source"] for s in detail["sources"]], ["fixture", "second"])

    def test_closed_or_excluded_listings_are_hidden_but_retained(self):
        blocked = replace(self.job, ref="blocked", company="T-Chef", url=self.job.url + "/blocked")
        jobs.save(self.db, [self.job, blocked])
        code, _ = self.job.record()
        self.db.execute("INSERT INTO radar_state VALUES (?, 1)", (code,))
        jobs.apply_visibility(self.db)
        self.assertEqual(list(jobs.search(self.db, {})), [])
        self.assertEqual(jobs.detail(self.db, code, fetch_missing=False)["active"], 0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM jobs").fetchone()[0], 2)

    def test_salary_floor_uses_lower_bound_and_retains_unknown_by_default(self):
        paid = replace(self.job, ref="paid", url=self.job.url + "/paid",
                       low=180, high=260, currency="CNY", period="daily")
        jobs.save(self.db, [self.job, paid])
        cfg = {"salary_min": {"CNY/daily": 200}, "degrees": ["本科"]}
        self.assertEqual([r["ref"] for r in jobs.search(self.db, cfg)], ["alpha"])
        cfg["include_unknown_pay"] = False
        self.assertEqual(list(jobs.search(self.db, cfg)), [])
        cfg["salary_min"]["CNY/daily"] = 180
        self.assertEqual([jobs.display(r)["pay"] for r in jobs.search(self.db, cfg)], ["CNY 180–260/日"])

    def test_cli_search_overrides_saved_filters(self):
        jobs.save(self.db, [self.job])
        self.db.commit()
        filters = self.folder / "filters.json"
        filters.write_text('{"regions":["HK"],"cities":[]}', encoding="utf-8")
        output = StringIO()
        with (
            patch("src.catalog.query.FILTERS", filters),
            patch("src.catalog.storage.DATA", self.folder),
            patch("sys.argv", ["jobs.py", "search", "--regions", "CN", "--cities", "深圳"]),
            redirect_stdout(output),
        ):
            jobs.main()
        self.assertIn("CN-C55E9DC74F5E0E · 电气实习生", output.getvalue())

    def test_snapshot_salary_text(self):
        self.db.execute("CREATE TABLE job_text(job_id, description, requirements)")
        self.db.executemany("INSERT INTO job_text VALUES (?, ?, ?)", [
            ("explicit", None, "月薪：HKD 18-20K/月"),
            ("unspecified", "薪资：面议", None),
        ])
        self.assertEqual(sources.stated_pay(self.db), {"explicit": (18000, 20000, "HKD", "monthly")})


class ProviderTests(unittest.TestCase):
    def test_jobspy_location_and_category(self):
        self.assertEqual(sources.jobspy_city("Shenzhen, China", "CN"), "深圳")
        self.assertEqual(sources.jobspy_city("Hong Kong", "CN"), "")
        self.assertEqual(sources.jobspy_city("Hong Kong", "HK"), "香港 · Hong Kong")
        self.assertEqual(sources.job_kind("Software Engineer Intern"), "实习")
        self.assertEqual(sources.category("Software Engineer Intern"), "软件与数据")

    @patch("src.catalog.opencli.domestic_names", return_value={"深圳", "香港"})
    def test_opencli_displayed_daily_salary_and_location(self, _):
        item = dict(jobId="72", title="研发实习生", city="深圳", salary="180-250元/天",
                    url="https://jobs.51job.com/example?tracking=1")
        job = sources.frontpage_job(item)
        self.assertEqual((job.low, job.high, job.currency, job.period), (180, 250, "CNY", "daily"))
        self.assertEqual(job.url, "https://jobs.51job.com/example")
        self.assertIsNone(sources.frontpage_job(dict(item, city="香港")))
