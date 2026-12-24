"""Read-only job queries, filters and resolution of the official posting."""
from contextlib import closing
from datetime import date
import json
import re
from urllib.parse import urlsplit

from flask import Blueprint, abort, jsonify, request

from src.catalog import company_sizes
from src.catalog.details import detail
from src.catalog.query import display, degree_label, degree_clause
from src.application.channels import route
from src.tracking import eligibility
from .storage import CODES


def annotate(rows, db):
    profile=eligibility.profile(db)
    for row in rows:
        row["eligibility"]=eligibility.evaluate(row,profile,
            eligibility.policy_for(db,row.get("company",""),row.get("graduation","") or ""))
    return rows


COLS = "code,first,active,region,category,kind,title,company,city,low,high,period,currency,posted,observed,deadline,degree,graduation,url,source"


def metadata(data, catalogue, cached):
    key=(data, (data/"jobs.sqlite").stat().st_mtime_ns, date.today())
    if key!=cached[0]:
        with closing(catalogue()) as db:
            active=" FROM jobs WHERE active=1 AND (deadline='' OR deadline>=date('now','localtime'))"
            groups={r[0]:r[1] for r in db.execute("SELECT region,count(*)"+active+" GROUP BY region")}
            facets={"size":company_sizes.LABELS}
            for col in ("category","degree","graduation","kind"):
                facets[col]=[r[0] for r in db.execute(f"SELECT {col}"+active+f" GROUP BY {col} ORDER BY count(*) DESC") if r[0]]
            aliases={raw:degree_label(raw) for raw in facets["degree"]}
            facets["degree"]=list(dict.fromkeys(aliases.values()))
            stamp=db.execute("SELECT max(observed)"+active).fetchone()[0]
            refresh=db.execute("SELECT value FROM metadata WHERE key='status'").fetchone()
            cached=(key,dict(groups=groups,facets=facets,degree_aliases=aliases,stamp=stamp,
                             refresh_status=json.loads(refresh[0]) if refresh else [],size_rule=company_sizes.RULE))
    return cached


def get_job(catalogue, code, *, fetch_missing=True):
    if not CODES.fullmatch(code):
        abort(404)
    with closing(catalogue()) as db:
        if not db.execute("SELECT 1 FROM jobs WHERE code=?",(code,)).fetchone():
            abort(404)
        j=detail(db,code,fetch_missing=fetch_missing)
        info=db.execute("SELECT size, employees, scope, evidence, checked FROM company_sizes WHERE employer=?",(j["company"],)).fetchone()
        j["size"]=info["size"] if info else "规模未知"
        j["size_info"]=dict(info) if info else None
        if j["region"] in ("HK","香港") and j["source"] in ("seek","indeed"):
            alternatives=db.execute("""SELECT code FROM jobs WHERE active=1 AND region='HK'
                AND source='job_radar' AND lower(title)=lower(?) AND lower(company)=lower(?)
                AND (deadline='' OR deadline>=?) LIMIT 2""",(j["title"],j["company"],date.today().isoformat())).fetchall()
            if len(alternatives)==1:
                alt=detail(db,alternatives[0][0])
                if alt.get("source_kind")=="official" and alt.get("active") and alt.get("scope")=="岗位来源":
                    j["official"]=alt["url"]
                    j["apply_description"]=alt["description"]
    j["channel"],j["recipient"]=route(j)
    if j.get("official"):
        j["channel"],j["recipient"]=route({**j,"url":j["official"],"description":j["apply_description"]})
    j["host"]=urlsplit(j["url"]).hostname
    return j


def blueprint(catalogue, get_job, get_metadata, token, state):
    bp = Blueprint("catalogue", __name__)

    @bp.get("/api/meta")
    def meta():
        return jsonify(**get_metadata(), token=token)


    @bp.get("/api/jobs")
    def listings():
        q=request.args
        where=["active=1","(deadline='' OR deadline>=?)"]
        params=[date.today().isoformat()]
        for col in ("region","category","graduation","kind"):
            values=q.getlist(col)
            if values:
                where.append(col+" IN ("+",".join("?" for _ in values)+")")
                params.extend(values)
        city=[s.strip() for s in re.split("[,，、]",q.get("city","")) if s.strip()]
        if city:
            where.append("("+" OR ".join("instr(city,?)>0" for _ in city)+")")
            params.extend(city)
        if q.get("q","").strip():
            where.append("(instr(lower(title),lower(?)) OR instr(lower(company),lower(?)) OR code=?)")
            params.extend([q["q"].strip()]*2+[q["q"].strip().upper()])
        for col,key,sign in (("posted","since",">="),("deadline","until","<=")):
            if q.get(key):
                where.append(f"({col}!='' AND {col}{sign}?)")
                params.append(date.fromisoformat(q[key]).isoformat())
        if q.get("known")=="1":
            where.append("low IS NOT NULL")
        if q.get("min"):
            where.append("((currency=? AND period=? AND low>=?)"+("" if q.get("known")=="1" else " OR low IS NULL")+")")
            params.extend([q.get("currency","CNY"),q.get("period","monthly"),float(q["min"])])
        sizes=q.getlist("size")
        size_value="COALESCE(s.size,'规模未知')"
        if sizes:
            where.append(size_value+" IN ("+",".join("?" for _ in sizes)+")")
            params.extend(sizes)
        sort={"recent":"posted DESC, observed DESC","closing":"(deadline=''),deadline ASC,posted DESC",
              "seen":"first DESC,observed DESC,posted DESC"}.get(q.get("order"),"posted DESC,observed DESC")
        verdict=q.get("eligibility")
        if verdict and verdict not in eligibility.STATUSES:
            abort(400,description="未知的毕业资格状态。")
        with closing(catalogue()) as db, state() as store:
            if q.getlist("degree"):
                clause, values=degree_clause(db,q.getlist("degree"))
                where.append(clause)
                params.extend(values)
            condition=" FROM jobs LEFT JOIN company_sizes s ON s.employer=jobs.company WHERE "+" AND ".join(where)
            select="SELECT "+COLS+", "+size_value+" AS size"+condition+" ORDER BY "+sort+", code"
            if verdict:
                matches=[r for r in annotate([display(r) for r in db.execute(select,params)],store)
                         if r["eligibility"]["status"]==verdict]
                count=len(matches)
                page=max(1,min(int(q.get("page",1)),max(1,(count+19)//20)))
                rows=matches[(page-1)*20:page*20]
            else:
                count=db.execute("SELECT count(*)"+condition,params).fetchone()[0]
                page=max(1,min(int(q.get("page",1)),max(1,(count+19)//20)))
                rows=annotate([display(r) for r in db.execute(select+" LIMIT 20 OFFSET ?",
                                                              [*params,(page-1)*20])],store)
        return jsonify(rows=rows,total=count,page=page)


    @bp.get("/api/job/<code>")
    def get_detail(code):
        j=get_job(code, fetch_missing=False)
        with state() as db:
            annotate([j],db)
        return jsonify(j)


    return bp
