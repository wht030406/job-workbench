"""Bridge a selected catalogue job or supplied JD to the installed Resume Workbench."""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from jobs import connect, detail
from sources import ROOT

SKILL = ROOT / "tools/skills/resume-workbench"
PROGRAM = SKILL / "scripts/resume.py"


def workbench(python, command, *arguments):
    result = subprocess.run([str(python), str(PROGRAM), command, *map(str, arguments)],
                            encoding="utf-8", errors="replace", capture_output=True,
                            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),
                            env={**os.environ, "PYTHONIOENCODING":"utf-8","PYTHONUTF8":"1"})
    if result.returncode:
        raise SystemExit(result.stderr or result.stdout)
    return json.loads(result.stdout)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action",choices=["prepare","build"])
    parser.add_argument("target",help="岗位编号，或已读取的原文 UTF-8 文件")
    parser.add_argument("--master",required=True,type=Path)
    parser.add_argument("--python",type=Path,required=True,help="Codex 文档运行时 Python")
    parser.add_argument("--select",action="append",default=[])
    parser.add_argument("--out",type=Path,default=ROOT/"投递材料")
    args = parser.parse_args()
    path = Path(args.target)
    if path.is_file():
        jd = path.read_text(encoding="utf-8-sig")
        code = "JD-"+hashlib.sha256(jd.encode()).hexdigest()[:14].upper()
    else:
        with closing(connect()) as db:
            job = detail(db,args.target)
        if not job["description"].strip():
            raise SystemExit("请从此招聘页读取原文并作为文件传入："+job["url"])
        jd = "\n".join([job["title"],job["company"],job["url"],job["description"]])
        code = job["code"]
    if not jd.strip():
        raise SystemExit("岗位正文为空")
    folder = args.out / code
    folder.mkdir(parents=True,exist_ok=True)
    # An independent directory prevents parallel applications overwriting a JD or check.
    from uuid import uuid4
    version = folder / uuid4().hex[:12]
    version.mkdir()
    target = version / "岗位原文.txt"
    target.write_text(jd,encoding="utf-8")
    def run(command, *params):
        result = workbench(args.python,command,*params)
        (version/(command+".json")).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
        return result
    run("validate",args.master)
    recommendation = run("tailor","--master",args.master,"--jd",target)
    if args.action=="prepare":
        print(json.dumps(recommendation,ensure_ascii=False))
        print(version)
        return
    if not args.select:
        parser.error("build 需要通过 --select 明确提供已确认的经历编号")
    options = [arg for item in args.select for arg in ("--select",item)]
    result = run("build","--master",args.master,"--jd",target,"--outdir",version,*options)
    location = Path(result["manifest"]).parent
    checked = run("check","--docx",location/"resume.docx","--pdf",location/"resume.pdf",
                  "--payload",location/"payload.json")
    if not checked.get("ok"):
        raise SystemExit("文件检查未通过："+str(version))
    print(location)


if __name__=="__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()

