"""Command line and compatibility imports for the local job catalogue."""
import argparse
import json
import sys
from contextlib import closing

from src.catalog.details import detail
from src.catalog.digest import HEADERS, line, report, safe_cell
from src.catalog.query import degree_clause, degree_label, display, read_filters, search
from src.catalog.runtime import DATA, DAY, FILTERS, NOW, OUT, ROOT, run_tool
from src.catalog.storage import COLUMNS, apply_visibility, connect, role_key, save
from src.catalog.sync import refresh, sync_radar, update_radar
from sources import Job, discover_jobs, local, opencli, queries, radar_jobs, stated_pay

__all__ = [
    "COLUMNS", "DATA", "DAY", "FILTERS", "HEADERS", "Job", "NOW", "OUT", "ROOT",
    "apply_visibility", "connect", "degree_clause", "degree_label", "detail", "discover_jobs",
    "display", "line", "local", "main", "opencli", "queries", "radar_jobs", "read_filters",
    "refresh", "report", "role_key", "run_tool", "safe_cell", "save", "search", "stated_pay",
    "sync_radar", "update_radar",
]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("action",choices=["refresh","report","search","show","jd"])
    p.add_argument("code",nargs="?")
    p.add_argument("--cached-radar",action="store_true")
    for key in ["regions","cities","categories","types","keywords","exclude","degrees","graduations","sizes"]:
        p.add_argument("--"+key,nargs="+")
    p.add_argument("--posted-since")
    p.add_argument("--limit",type=int,default=30)
    args = p.parse_args()
    with closing(connect()) as db:
        if args.action=="refresh":
            refresh(db,args.cached_radar)
        if args.action in ("refresh","report"):
            report(db,read_filters(args))
        elif args.action=="search":
            import itertools
            for r in itertools.islice(search(db,read_filters(args)),args.limit):
                print(line(display(r)))
        else:
            if not args.code:
                p.error("请提供岗位编号")
            d = detail(db,args.code)
            if args.action=="show":
                print(json.dumps(d,ensure_ascii=False,indent=2))
            else:
                if not d["description"]:
                    raise SystemExit("岗位正文字段缺失，请读取招聘原文："+d["url"])
                folder = ROOT / "投递材料" / d["code"]
                folder.mkdir(parents=True,exist_ok=True)
                path = folder / "岗位原文.txt"
                path.write_text("\n".join((d["title"],d["company"],d["url"],d["description"])),encoding="utf-8")
                print(path)


if __name__=="__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
