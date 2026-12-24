import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from src.application import workbench_tasks as tasks


@unittest.skipUnless(os.name == "nt", "Windows desktop launcher")
class DesktopCodexTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cli = self.root / "app/resources/codex.exe"
        self.cli.parent.mkdir(parents=True)
        self.cli.touch()
        env = patch.dict(os.environ, {"CODEX_APP_RUNTIME_CLI_PATH": "", "PATH": "."})
        env.start()
        self.addCleanup(env.stop)

    @patch("src.application.workbench_tasks.subprocess.run")
    def test_runtime_before_path(self, run):
        other = self.root / "codex.cmd"
        other.touch()
        os.environ["PATH"] = str(self.root)
        os.environ["CODEX_APP_RUNTIME_CLI_PATH"] = str(self.cli)
        self.assertEqual(tasks.find_codex(), str(self.cli))
        os.environ["CODEX_APP_RUNTIME_CLI_PATH"] = str(self.root / "old.exe")
        self.assertEqual(tasks.find_codex(), str(other))
        run.assert_not_called()

    @patch("src.application.workbench_tasks.subprocess.run")
    def test_desktop_without_path(self, run):
        run.return_value.stdout = str(self.root) + "\r\n"
        self.assertEqual(tasks.find_codex(), str(self.cli))
        self.assertIn("Get-AppxPackage -Name OpenAI.Codex", run.call_args.args[0][-1])
        self.assertEqual(run.call_args.kwargs["creationflags"], subprocess.CREATE_NO_WINDOW)

    @patch("src.application.workbench_tasks.subprocess.run")
    def test_missing_or_inaccessible_package(self, run):
        for failure in ("", str(self.root / "removed"), PermissionError(),
                        subprocess.TimeoutExpired("powershell", 10)):
            run.side_effect = failure if isinstance(failure, Exception) else None
            run.return_value.stdout = failure
            with self.subTest(failure=failure), self.assertRaises(tasks.NeedsInput):
                tasks.find_codex()
