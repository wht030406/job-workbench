"""Build the daily Markdown digest and complete CSV export."""
import csv
import json
import os
import tempfile
from collections import Counter, defaultdict
from datetime import timedelta

from .query import display, search
from .runtime import DAY, NOW, OUT

HEADERS = {"code":"编号","region":"地区","category":"职类","kind":"招聘类型","title":"岗位","company":"公司",
           "size":"公司规模","city":"城市","pay":"薪资","degree":"学历","graduation":"届次","posted":"发布日期",
           "deadline":"截止日期","observed":"来源观测日期","first":"本地首次收录","url":"招聘原文"}


def safe_cell(value):
    s = str(value or "")
    return "'"+s if s.lstrip().startswith(("=", "+", "-", "@")) else s


def line(r):
    return f"- {r['code']} · {r['title']} · {r['company']} · {r['city']} · {r['kind']} · {r['pay']} · 截止 {r['deadline'] or '未披露'} · [原文]({r['url']})"


def report(db, cfg):
    OUT.mkdir(exist_ok=True)
    status = db.execute("SELECT value FROM metadata WHERE key='status'").fetchone()
    notes = json.loads(status[0]) if status else []
    counts, added, categories = Counter(), Counter(), Counter()
    samples, urgent = defaultdict(list), []
    focus = cfg.get("daily_recommendations", {})
    cities = focus.get("mainland_cities", [])
    nationwide = not cities or NOW.month in focus.get("nationwide_months", [])
    include_hk = focus.get("include_hong_kong", True)
    scope = ("全国" if nationwide else "、".join(cities)) + ("＋香港" if include_hk else "")
    soon = (NOW.date()+timedelta(days=7)).isoformat()
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8-sig", newline="", dir=OUT,
                                     delete=False, suffix=".csv") as f:
        writer = csv.writer(f)
        writer.writerow(HEADERS.values())
        for row in search(db, cfg):
            d = display(row)
            writer.writerow(safe_cell(d[key]) for key in HEADERS)
            if row["region"] == "HK":
                if not include_hk:
                    continue
            elif not nationwide and not any(city in row["city"] for city in cities):
                continue
            counts[d["region"]] += 1
            categories[d["category"]] += 1
            is_new = row["first"] == DAY
            added[d["region"]] += is_new
            near = DAY <= d["deadline"] <= soon
            if near:
                urgent.append((d["deadline"],d["code"],line(d)))
            priority_city = row["region"] == "CN" and any(city in row["city"] for city in cities)
            bucket = d["region"]
            if priority_city:
                bucket = "优先城市"
                if d["kind"] == ("校招" if nationwide else "实习"):
                    bucket = "优先岗位"
            group = samples[(d["category"],bucket)]
            if (is_new or near) and len(group)<3:
                group.append(line(d))
    os.replace(f.name, OUT / "全部岗位.csv")
    text = [f"# {DAY} 岗位简报", "", f"今日推荐范围为{scope}。首次收录按本地建库日期统计。招聘状态以原文为准。", "",
            "｜".join(f"{r}收录 {counts[r]:,} 条，本日首次收录 {added[r]:,} 条" for r in ("大陆","香港")),
            "", "[下载可筛选的完整清单](全部岗位.csv)", "", "## 未来七天截止", "",
            f"共 {len(urgent)} 条。以下优先列出截止最早的岗位。", *[s for _,_,s in sorted(urgent)[:10]],
            "", "## 按职类浏览", ""]
    for cat, count in categories.most_common():
        cn, hk = samples[(cat,"大陆")], samples[(cat,"香港")]
        local = samples[(cat,"优先岗位")] + samples[(cat,"优先城市")]
        preview = (local[:1]+hk[:1]+cn[:1]+local[1:]+cn[1:]+hk[1:])[:3]
        text.extend([f"### {cat}（{count:,} 条）", "", *(preview or ["本日无新增或临期预览。"]), ""])
    text.extend(["## 数据源", "", *["- "+note for note in notes]])
    path = OUT / (DAY+".md")
    with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",dir=OUT,delete=False) as f:
        f.write("\n".join(text)+"\n")
    os.replace(f.name,path)
    print(text[4], "\n", path)
    for note in notes:
        print(note)
