"""Personal originals and their shared on-disk and web classification."""
import hashlib
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PERSONAL = ROOT / "个人材料"
SORTED = "原始资料"
INBOX = "其他与待核实"
_catalog_path = ROOT / "data/material-categories.json"
CATALOG = json.loads(_catalog_path.read_text(encoding="utf-8")) if _catalog_path.is_file() else {INBOX: []}


def originals():
    # Directory links in the classified view point back to original source trees.
    for folder, dirs, files in os.walk(PERSONAL):
        base = Path(folder)
        dirs[:] = sorted(d for d in dirs if (base / d).resolve() == base / d)
        for name in sorted(files):
            path = base / name
            if not name.startswith("~$") and path.suffix.lower() != ".lnk" and path.resolve() == path:
                yield path
    for path in sorted(ROOT.iterdir()):
        if path.name in {"requirements.txt", "requirements-optional.txt"}:
            continue
        if (path.is_file() and path.resolve() == path and not path.name.startswith("~$")
                and (path.suffix.lower() in {".docx", ".doc", ".pdf", ".txt"}
                     or path.suffix.lower() == ".md" and any(word in path.stem for word in ("经历","简历","项目经历")))):
            yield path


def file_key(path):
    return hashlib.sha256(path.relative_to(ROOT).as_posix().encode()).hexdigest()


def grouped_files(paths):
    groups = {category: {} for category in CATALOG}
    sources = {}
    for category, entries in CATALOG.items():
        for entry in entries:
            name = entry["name"]
            groups[category][name] = dict(name=name, note=entry["note"], files=[], references=[])
            for source in entry["sources"]:
                sources[PERSONAL / source] = category, name
            for reference in entry.get("references", []):
                p = PERSONAL / reference
                if p.is_file():
                    groups[category][name]["references"].append(dict(name=p.name, id=file_key(p)))
    flat = []
    for path in paths:
        if path in {PERSONAL / "master.json", PERSONAL / "项目经历分类清单.md"}:
            continue
        category, name = INBOX, "待归类原件"
        rel = path.relative_to(ROOT)
        if path.is_relative_to(PERSONAL / SORTED):
            parts = path.relative_to(PERSONAL / SORTED).parts
            if len(parts) >= 2 and parts[0] in groups:
                category = parts[0]
                name = parts[1] if len(parts) >= 3 else "新增材料"
        else:
            for parent in (path, *path.parents):
                if parent in sources:
                    category, name = sources[parent]
                    break
        item = dict(name=path.name, path=rel.as_posix(), size=path.stat().st_size, id=file_key(path))
        flat.append(item)
        project = groups[category].setdefault(name,dict(name=name,note="",files=[],references=[]))
        project["files"].append(item)
    return [dict(name=c, projects=list(ps.values()), count=sum(len(p["files"]) for p in ps.values()))
            for c, ps in groups.items()], flat
