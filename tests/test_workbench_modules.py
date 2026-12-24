"""Check module wiring with local fixtures and no live network or browser."""
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urljoin

import workbench as web
from src.application import workbench_tasks as tasks
from src.application import site_delivery


class WorkbenchModuleTests(unittest.TestCase):
    def test_all_routes_and_write_guards(self):
        app = web.build_app()
        urls = {method: {r.rule for r in app.url_map.iter_rules() if method in r.methods}
                for method in ("GET", "POST")}
        self.assertEqual(urls["GET"], {
            "/api/events",
            "/api/timeline/<code>",
            "/api/profile",
            "/api/policies",
            "/api/policy/suggest/<code>",
            "/api/reminders",
            "/api/reminder/<key>.ics",
            "/api/mail/config",
            "/api/candidates",
            "/api/calendar",
            "/api/calendar/event/<int:event_id>/ics",
            "/api/calendar/feed.ics",
            "/api/progress",
            "/", "/assets/<path:filename>", "/api/meta", "/api/jobs", "/api/job/<code>",
            "/api/queue", "/api/templates", "/api/template/sample/<key>/<ext>",
            "/api/revision/<code>/<version>", "/api/file/<code>/<version>/<ext>",
            "/api/materials", "/api/materials/file/<key>",
        })
        self.assertEqual(urls["POST"], {
            "/api/profile",
            "/api/policy",
            "/api/reminder/dismiss",
            "/api/mail/config",
            "/api/mail/sync",
            "/api/mail/confirm",
            "/api/mail/reject",
            "/api/progress/check",
            "/api/progress/confirm",
            "/api/progress/reject",
            "/api/progress/manual",
            "/api/assist/<action>", "/api/select", "/api/queue/resolve", "/api/queue/clear",
            "/api/template/default", "/api/template/apply", "/api/revision/<code>/<version>",
            "/api/batch/<action>", "/api/materials", "/api/mail",
        })
        client = app.test_client()
        for path in urls["POST"]:
            url = re.sub(r"<[^>]+>", "fixture", path)
            with self.subTest(path=path):
                self.assertEqual(client.post(url, json={}).status_code, 403)
                self.assertEqual(client.post(url, json={}, headers={
                    "Origin": "http://other.invalid", "X-Workbench": web.TOKEN
                }).status_code, 403)

    def test_browser_imports_and_styles_are_served(self):
        client = web.app.test_client()
        with client.get("/") as response:
            html = response.get_data(as_text=True)
        pending = set(re.findall(r'(?:src|href)="(/assets/[^"]+)"', html))
        self.assertIn("/assets/app.js", pending)
        seen = set()
        while pending:
            path = pending.pop()
            seen.add(path)
            with client.get(path) as response:
                self.assertEqual(response.status_code, 200, path)
                if path.endswith(".js"):
                    self.assertIn(response.mimetype, ("text/javascript", "application/javascript"))
                    imports = re.findall(r"""(?:from|import)\s*['"]([^'"]+)['"]""",
                                         response.get_data(as_text=True))
                    pending.update(urljoin(path, name) for name in imports)
                    pending.difference_update(seen)
        self.assertIn("/assets/assist.js", seen)

    def test_site_adapter_uses_configured_browser_folder(self):
        job = {"title": "Test", "company": "Fixture", "url": "https://example.invalid/job"}
        with tempfile.TemporaryDirectory() as tmp, patch.object(tasks, "ROOT", Path(tmp)), \
                patch.object(tasks, "public_url") as check, \
                patch("playwright.sync_api.sync_playwright") as playwright, \
                patch.object(site_delivery, "submit_form", return_value=("已提交", "mock")) as send:
            launch = playwright.return_value.__enter__.return_value.chromium.launch_persistent_context
            ctx = launch.return_value
            page = ctx.new_page.return_value
            page.url = job["url"]
            page.locator.return_value.inner_text.return_value = "Test Fixture"
            page.locator.return_value.count.return_value = 1
            result = tasks.apply_site(job, {}, Path(tmp)/"example.pdf")
            self.assertEqual(result, ("已提交", "mock"))
            check.assert_called_once_with(job["url"])
            self.assertEqual(Path(launch.call_args.args[0]), Path(tmp)/"data"/"网申浏览器")
            send.assert_called_once()
            ctx.close.assert_called_once()

    def test_resume_generation_preserves_two_page_requirement(self):
        import json
        from src.resume import resumes

        with tempfile.TemporaryDirectory() as tmp, patch.multiple(tasks, PERSONAL=Path(tmp), OUTPUT=Path(tmp)), \
                patch("src.resume.resume_fast.load_base", return_value=None), \
                patch.object(resumes, "tailor_job", return_value={}) as tailor, \
                patch.object(resumes, "run_matcher", return_value={}) as matcher:
            master = {"profile": {}, "summary": "", "additional": {}}
            (Path(tmp)/"master.json").write_text(json.dumps(master), encoding="utf8")
            counts = iter([1, 2])

            def render(folder, *args, **kwargs):
                (folder/"check.json").write_text(json.dumps({"page_count": next(counts)}))

            with patch.object(resumes, "export_review", side_effect=render):
                result = tasks.make_resume({"code": "fixture", "description": "fixture"})
            self.assertEqual(tailor.call_count, 2)
            self.assertEqual(json.loads((result/"check.json").read_text())["page_count"], 2)
            self.assertEqual(matcher.call_args.kwargs["file_path"], str(result/"resume.pdf"))
