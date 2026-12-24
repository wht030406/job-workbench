"""Local examples explicitly revised by the user."""
import json
import hashlib
import re
from difflib import SequenceMatcher


def direction(title, category):
    for pattern, label in [
        (r"AI.*产品|产品.*AI", "AI产品"), (r"产品", "产品"),
        (r"智能体|agent", "智能体开发"), (r"视觉|ISP|图像", "视觉与成像"),
        (r"电机|电驱", "电驱工程"), (r"光学|光电", "光学与光电"),
        (r"测试", "测试"), (r"量化", "量化研究"),
    ]:
        if re.search(pattern,title,re.I):
            return label
    return re.sub(r'[^\w一-龥-]+','_',category or '综合')[:48]


def title_key(title):
    return re.sub(r'实习生?|工程师|校招|招聘|应届|[\W_]+','',title.casefold())


def matches(root,job):
    group=direction(job["title"],job.get("category"))
    target=title_key(job["title"])
    ranked=[]
    for path in (root/"简历样例库"/group).glob("*/*/样例.json"):
        example=json.loads(path.read_text(encoding="utf8"))
        regions = {"香港":"HK","大陆":"CN"}
        if regions.get(example["region"],example["region"])!=regions.get(job["region"],job["region"]) or not (path.parent/"resume.pdf").is_file():
            continue
        ratio=SequenceMatcher(None,target,title_key(example["title"])).ratio()
        if ratio>=0.45 or (group!=job.get("category") and group!="综合"):
            ranked.append((ratio,path.stat().st_mtime,path.parent,example))
    newest={}
    for item in sorted(ranked,key=lambda r:r[1]):
        newest[item[3]["code"]]=item
    return sorted(newest.values(),key=lambda r:r[:2],reverse=True)


def reusable(root,job,template,master):
    for _,_,folder,example in matches(root,job):
        check=folder/"check.json"
        if not check.is_file() or json.loads(check.read_text(encoding="utf-8")).get("page_count")!=2:
            continue
        if not master.is_file() or hashlib.sha256(master.read_bytes()).hexdigest()!=example.get("master_hash"):
            continue
        if title_key(example["title"])!=title_key(job["title"]):
            continue
        if example["template"] not in (template,"uploaded-pdf"):
            continue
        jd="".join(job.get("description","").split())
        previous="".join(example["description"].split())
        if not jd or SequenceMatcher(None,jd,previous,autojunk=False).ratio()<0.88:
            continue
        if job["company"]!=example["company"]:
            # Only reuse across employers when the visible text can be checked.
            textfile=folder/("终稿文字.json" if example["template"]=="uploaded-pdf" else "岗位版.json")
            body="".join(textfile.read_text(encoding="utf8").split()) if textfile.is_file() else ""
            if len(body)<100 or "".join(example["company"].split()) in body:
                continue
        if hashlib.sha256((folder/"resume.pdf").read_bytes()).hexdigest()==example["version"]:
            return folder,example
