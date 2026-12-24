from pathlib import Path
import subprocess
import sys
import time
import urllib.request
import webbrowser
from tkinter import messagebox

ROOT = Path(__file__).resolve().parent
from config.workbench_address import URL
local = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def running():
    try:
        with local.open(URL, timeout=1) as r:
            return b"/assets/app.js" in r.read(8192)
    except OSError:
        return False


if __name__=="__main__":
    if not running():
        (ROOT/"data").mkdir(exist_ok=True)
        with (ROOT/"data/workbench.log").open("ab") as log:
            process = subprocess.Popen([sys.executable,str(ROOT/"workbench.py")],cwd=ROOT,
                                       stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
        for _ in range(50):
            if running():
                break
            time.sleep(.25)
    if running():
        webbrowser.open(URL)
    else:
        messagebox.showerror("求职工作台","本机网页未能启动，请检查 data/workbench.log。")

