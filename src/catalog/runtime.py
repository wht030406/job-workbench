"""Shared project paths, Beijing observation date and CLI process settings."""
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
OUT = ROOT / "岗位简报"
FILTERS = ROOT / "config" / "筛选条件.json"
os.environ["JOBRADAR_HOME"] = str(DATA / "radar")
NOW = datetime.now(timezone(timedelta(hours=8)))
DAY = NOW.date().isoformat()
BIN = Path(sys.executable).parent


def run_tool(tool, *args, timeout=300):
    result = subprocess.run([str(BIN / (tool + ".exe")), *args], cwd=ROOT,
                            env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"},
                            capture_output=True, encoding="utf-8", errors="replace", timeout=timeout,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout)[-1200:].strip())
    return result.stdout, result.stderr.strip()
