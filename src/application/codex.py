"""Locate the local Codex CLI and exchange JSON without shell interpolation."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import uuid

from .errors import NeedsInput


def windows_codex_install():
    """Resolve the current user's Store package after installs or updates."""
    shell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        result = subprocess.run(
            [str(shell), "-NoProfile", "-NonInteractive", "-Command",
             "[Console]::OutputEncoding=[Text.UTF8Encoding]::new(); "
             "(Get-AppxPackage -Name OpenAI.Codex -ErrorAction Stop).InstallLocation"],
            stdin=subprocess.DEVNULL, capture_output=True, encoding="utf-8-sig",
            timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=True)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None
    package = Path(result.stdout.strip())
    if package.is_absolute():
        return package / "app/resources/codex.exe"


def find_codex():
    runtime = Path(os.environ.get("CODEX_APP_RUNTIME_CLI_PATH", ""))
    if runtime.is_absolute() and runtime.is_file():
        return str(runtime)
    if os.name == "nt":
        # Python 3.11's which() prepends the working directory on Windows.
        for directory in os.get_exec_path():
            path = Path(directory.strip('"'))
            if path.is_absolute():
                for name in ("codex.exe", "codex.cmd", "codex.bat"):
                    if (path / name).is_file():
                        return str(path / name)
        bundled = windows_codex_install()
        if bundled and bundled.is_file():
            return str(bundled)
    else:
        exe = shutil.which("codex")
        if exe:
            return exe
    raise NeedsInput("未找到 Codex CLI。请检查 Codex 桌面应用是否已安装，或将 codex 加入 PATH 后重启工作台。")


def codex_json(prompt, folder):
    exe = find_codex()
    output = folder / ("response-"+uuid.uuid4().hex+".json")
    env = {k:v for k,v in os.environ.items() if k not in ("OPENAI_API_KEY","CODEX_API_KEY")}
    result = subprocess.run([exe,"exec","--ephemeral","--ignore-user-config","--skip-git-repo-check",
                             "--sandbox","read-only","-C",str(folder),"-o",str(output),"-"],
                            input=prompt,encoding="utf-8",errors="replace",capture_output=True,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),
                            env={**env,"PYTHONUTF8":"1"},timeout=600)
    if result.returncode or not output.is_file():
        raise NeedsInput("Codex 执行未完成，请检查当前 ChatGPT 登录、网络和额度，再重新生成。")
    raw = output.read_text(encoding="utf-8-sig").strip()
    if raw.startswith(chr(96)*3):
        raw = raw.partition("\n")[2].removesuffix(chr(96)*3).strip()
    return json.loads(raw)
