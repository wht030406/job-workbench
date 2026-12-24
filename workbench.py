"""Local job catalogue, Resume Matcher previews and confirmed applications."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import date, datetime
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from statistics import median
from time import time
from urllib.parse import urlsplit

from flask import Flask, abort, jsonify, request, send_file
from werkzeug.exceptions import HTTPException
from jobs import DATA, ROOT, connect as connect_jobs, display, detail, degree_label, degree_clause
import workbench_tasks as tasks
import company_sizes
import resume_styles as styles
import resume_examples as examples
import material_library as library

app = Flask(__name__,static_folder="ui",static_url_path="/assets")
app.config.update(MAX_CONTENT_LENGTH=16*1024*1024,TRUSTED_HOSTS=["127.0.0.1","localhost"])
from workbench_address import PORT
TOKEN = secrets.token_urlsafe(32)
MAIL = {}
pool = ThreadPoolExecutor(max_workers=1,thread_name_prefix="applications")
STATE = DATA/"workbench.sqlite"
FACETS = (None,None)
CODES = re.compile(r"(CN|HK)-[A-F0-9]{14}")
BUSY = ("生成中","投递中","已提交","邮件已发送","待核实")
COLS = "code,first,active,region,category,kind,title,company,city,low,high,period,currency,posted,observed,deadline,degree,graduation,url,source"


@contextmanager
def state():
    with closing(sqlite3.connect(STATE,timeout=30)) as db:
        db.row_factory=sqlite3.Row
        with db:
            yield db


def catalogue():
    db=sqlite3.connect((DATA/"jobs.sqlite").as_uri()+"?mode=ro",uri=True,timeout=30)
    db.row_factory=sqlite3.Row
    return db


def init():
    if not (DATA/"jobs.sqlite").exists():
        with closing(connect_jobs(DATA)):
            pass
    with closing(sqlite3.connect(DATA/"jobs.sqlite")) as db:
        company_sizes.create_table(db)
    with state() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS items(code TEXT PRIMARY KEY, selected INTEGER DEFAULT 1,
                   status TEXT DEFAULT '已选', note TEXT DEFAULT '', folder TEXT DEFAULT '', version TEXT DEFAULT '',
                   channel TEXT DEFAULT '', recipient TEXT DEFAULT '', subject TEXT DEFAULT '', stamp TEXT DEFAULT '',
                   receipt TEXT DEFAULT '')""")
        if "target_url" not in {r[1] for r in db.execute("PRAGMA table_info(items)")}:
            db.execute("ALTER TABLE items ADD COLUMN target_url TEXT DEFAULT ''")
        if "resume_engine" not in {r[1] for r in db.execute("PRAGMA table_info(items)")}:
            db.execute("ALTER TABLE items ADD COLUMN resume_engine TEXT DEFAULT ''")
            db.execute("""UPDATE items SET status='旧稿待重做',note='上轮审核稿，可查看。重新生成将使用 Resume Matcher。'
                          WHERE version!='' AND status IN ('可预览','需处理','待生成')""")
        if "template_id" not in {r[1] for r in db.execute("PRAGMA table_info(items)")}:
            db.execute("ALTER TABLE items ADD COLUMN template_id TEXT DEFAULT ''")
        for column in ("generation_started", "generation_percent", "generation_seconds"):
            if column not in {r[1] for r in db.execute("PRAGMA table_info(items)")}:
                db.execute(f"ALTER TABLE items ADD COLUMN {column} INTEGER DEFAULT 0")
        db.execute("CREATE TABLE IF NOT EXISTS preferences(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        if "attempt" not in {r[1] for r in db.execute("PRAGMA table_info(items)")}:
            db.execute("ALTER TABLE items ADD COLUMN attempt TEXT DEFAULT ''")
        if "submit_phase" not in {r[1] for r in db.execute("PRAGMA table_info(items)")}:
            db.execute("ALTER TABLE items ADD COLUMN submit_phase TEXT DEFAULT ''")
        db.execute("UPDATE items SET attempt=lower(hex(randomblob(16))) WHERE status IN ('投递中','待核实') AND attempt=''")
        db.execute("""CREATE TABLE IF NOT EXISTS submission_checks(
                   attempt TEXT PRIMARY KEY, code TEXT, version TEXT, previous_note TEXT,
                   resolution TEXT, checked_at TEXT)""")
        db.execute("""UPDATE items SET status='需处理',note='工作台在提交前中断，请核对后再试。'
                      WHERE status='投递中' AND submit_phase='preparing'""")
        db.execute("UPDATE items SET status='待核实',note='服务在提交期间中断，请核实官网或邮件记录。' WHERE status='投递中'")
        db.execute("UPDATE items SET status='可预览',note='更新中断，已保留上一版。' WHERE status='生成中' AND version!='' AND resume_engine='Resume Matcher'")
        db.execute("UPDATE items SET status='待生成',note='服务已重新启动，可重新生成。' WHERE status='生成中'")


@app.before_request
def origin_check():
    if request.method!="GET" and (request.headers.get("X-Workbench")!=TOKEN or
                                  request.headers.get("Origin")!=request.host_url.rstrip("/")):
        abort(403)


@app.after_request
def headers(response):
    response.headers.update({"X-Content-Type-Options":"nosniff","Cache-Control":"no-store",
                             "Referrer-Policy":"no-referrer","X-Frame-Options":"SAMEORIGIN",
                             "Content-Security-Policy":"default-src 'self'; style-src 'self'; frame-src 'self'; object-src 'none'; frame-ancestors 'self'"})
    return response


@app.errorhandler(Exception)
def error(e):
    if isinstance(e,HTTPException):
        return jsonify(error=e.description),e.code
    if isinstance(e,(ValueError,tasks.NeedsInput)):
        return jsonify(error=str(e)),400
    app.logger.exception("workbench error")
    return jsonify(error="操作失败，请重试或检查本机服务日志"),500


@app.get("/")
def index():
    return app.send_static_file("index.html")


@app.get("/api/meta")
def meta():
    global FACETS
    key=((DATA/"jobs.sqlite").stat().st_mtime_ns,date.today())
    if key!=FACETS[0]:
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
            FACETS=(key,dict(groups=groups,facets=facets,degree_aliases=aliases,stamp=stamp,
                             refresh_status=json.loads(refresh[0]) if refresh else [],size_rule=company_sizes.RULE))
    return jsonify(**FACETS[1],token=TOKEN)


@app.get("/api/jobs")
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
    with closing(catalogue()) as db:
        if q.getlist("degree"):
            clause, values=degree_clause(db,q.getlist("degree"))
            where.append(clause)
            params.extend(values)
        condition=" FROM jobs LEFT JOIN company_sizes s ON s.employer=jobs.company WHERE "+" AND ".join(where)
        count=db.execute("SELECT count(*)"+condition,params).fetchone()[0]
        page=max(1,min(int(q.get("page",1)),max(1,(count+19)//20)))
        rows=[display(r) for r in db.execute("SELECT "+COLS+", "+size_value+" AS size"+condition+" ORDER BY "+sort+", code LIMIT 20 OFFSET ?",[*params,(page-1)*20])]
    return jsonify(rows=rows,total=count,page=page)


def get_job(code, *, fetch_missing=True):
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
    j["channel"],j["recipient"]=tasks.route(j)
    if j.get("official"):
        j["channel"],j["recipient"]=tasks.route({**j,"url":j["official"],"description":j["apply_description"]})
    j["host"]=urlsplit(j["url"]).hostname
    return j


@app.get("/api/job/<code>")
def get_detail(code):
    return jsonify(get_job(code, fetch_missing=False))


def update(code,**changes):
    changes["stamp"]=datetime.now().isoformat(timespec="seconds")
    with state() as db:
        db.execute("UPDATE items SET "+",".join(k+"=?" for k in changes)+" WHERE code=?",[*changes.values(),code])


@app.get("/api/queue")
def queue():
    with state() as db, closing(catalogue()) as cat:
        result=[]
        durations=[r[0] for r in db.execute("SELECT generation_seconds,folder FROM items WHERE generation_seconds>0 ORDER BY stamp DESC LIMIT 30")
                   if (Path(r[1])/"用时.json").is_file()]
        for r in db.execute("SELECT * FROM items WHERE selected=1 OR status IN ('已提交','邮件已发送','待核实','投递中') ORDER BY stamp DESC,code"):
            job=cat.execute("SELECT title,company,url FROM jobs WHERE code=?",(r["code"],)).fetchone()
            if job:
                item=dict(r)
                item["pages"]=len(list((Path(item["folder"])/"pages").glob("page-*.png"))) if item["version"] else 0
                item.pop("folder")
                result.append({**item,**dict(job)})
    return jsonify(rows=result, typical_seconds=round(median(durations)) if durations else None)


@app.post("/api/select")
def select():
    body=request.get_json()
    code=body["code"]
    with closing(catalogue()) as db:
        if not db.execute("SELECT 1 FROM jobs WHERE code=?",(code,)).fetchone():
            abort(404)
    with state() as db:
        db.execute("INSERT INTO items(code,selected) VALUES(?,?) ON CONFLICT(code) DO UPDATE SET selected=excluded.selected",
                   (code,int(bool(body["selected"]))))
    return jsonify(ok=True)


@app.post("/api/queue/resolve")
def resolve_submission():
    """Record an explicit local check. This endpoint never queues a submission."""
    body=request.get_json()
    if (not isinstance(body,dict) or not isinstance(body.get("code"),str)
            or not CODES.fullmatch(body["code"]) or not isinstance(body.get("attempt"),str)
            or not body["attempt"] or body.get("result") not in ("sent","not_sent")):
        abort(400, description="请先核实本次投递结果。")
    with state() as db:
        db.execute("BEGIN IMMEDIATE")
        row=db.execute("SELECT * FROM items WHERE code=? AND status='待核实' AND attempt=?",
                       (body["code"],body["attempt"])).fetchone()
        if not row:
            abort(409,description="投递状态已经变化，请刷新后再核实。")
        confirmed=body["result"]=="sent"
        if confirmed:
            status="邮件已发送" if row["channel"]=="招聘邮箱" else "已提交"
            note="已人工核实投递成功。"
        else:
            status="可预览" if row["version"] and row["resume_engine"]=="Resume Matcher" else "已选"
            note="已人工核实未提交。重新投递前请核对简历与渠道。"
        now=datetime.now().isoformat(timespec="seconds")
        db.execute("INSERT INTO submission_checks VALUES (?,?,?,?,?,?)",
                   (row["attempt"],row["code"],row["version"],row["note"],body["result"],now))
        db.execute("UPDATE items SET status=?, note=?, stamp=?, selected=? WHERE code=?",
                   (status,note,now,row["selected"] if confirmed else 1,row["code"]))
    return jsonify(status=status)


@app.post("/api/queue/clear")
def clear_queue():
    body = request.get_json()
    codes = body.get("codes") if isinstance(body, dict) else None
    if not isinstance(codes, list) or not all(isinstance(c, str) and CODES.fullmatch(c) for c in codes):
        abort(400, description="岗位列表无效，请刷新后重试。")
    # Only deselect the confirmed rows. Recheck status inside the same transaction
    # so a concurrent submission or generation takes precedence.
    with state() as db:
        protected = ",".join("?" for _ in BUSY)
        changed = db.executemany(
            f"UPDATE items SET selected=0 WHERE code=? AND selected=1 AND status NOT IN ({protected})",
            ((code, *BUSY) for code in set(codes)),
        )
        removed = changed.rowcount
    return jsonify(removed=removed)


def default_template(db):
    saved=db.execute("SELECT value FROM preferences WHERE key='template'").fetchone()
    return saved[0] if saved else styles.DEFAULT


@app.get("/api/templates")
def template_list():
    from matcher_templates import TEMPLATE_CATALOG
    with state() as db:
        default=default_template(db)
    cards=[]
    for key,label in TEMPLATE_CATALOG.items():
        folder=styles.PREVIEWS/key
        if not all((folder/f).is_file() for f in ("preview.png","sample.pdf","check.json")):
            continue
        pages=json.loads((folder/"check.json").read_text(encoding="utf-8"))["page_count"]
        prefix=f"/api/template/sample/{key}/"
        cards.append(dict(id=key,label=label,pages=pages,preview=prefix+"preview",pdf=prefix+"pdf"))
    return jsonify(templates=cards,default_template=default)


@app.get("/api/template/sample/<key>/<ext>")
def template_sample(key,ext):
    from matcher_templates import TEMPLATE_CATALOG
    if key not in TEMPLATE_CATALOG or ext not in ("pdf","preview"):
        abort(404)
    file=styles.PREVIEWS/key/("sample.pdf" if ext=="pdf" else "preview.png")
    if not file.is_file():
        abort(404)
    return send_file(file,download_name=f"简历模板-{key}"+file.suffix)


@app.post("/api/template/default")
def save_default_template():
    key=styles.validate_style(request.get_json().get("template"))
    with state() as db:
        db.execute("INSERT OR REPLACE INTO preferences(key,value) VALUES('template',?)",(key,))
    return jsonify(ok=True,default_template=key)


@app.post("/api/template/apply")
def apply_template():
    body=request.get_json()
    code,version=body.get("code"),body.get("version")
    key=styles.validate_style(body.get("template"))
    if not isinstance(code,str) or not CODES.fullmatch(code) or not version:
        abort(400)
    with state() as db:
        row=db.execute("SELECT folder FROM items WHERE code=? AND version=? AND status='可预览' AND resume_engine='Resume Matcher' AND template_id!='uploaded-pdf'",(code,version)).fetchone()
    if not row:
        abort(409,description="简历版本或状态已变化，请刷新后再选样式。")
    folder=Path(row["folder"]).resolve()
    if not folder.is_relative_to(tasks.OUTPUT.resolve()):
        abort(400)
    styled=styles.render_variant(folder,key,tasks.DOC_PY)
    new_version=tasks.digest(styled/"resume.pdf")
    with state() as db:
        changed=db.execute("""UPDATE items SET template_id=?,folder=?,version=?,stamp=?
            WHERE code=? AND version=? AND status='可预览' AND resume_engine='Resume Matcher'""",
            (key,str(styled),new_version,datetime.now().isoformat(timespec="seconds"),code,version))
        if not changed.rowcount:
            abort(409,description="简历正在更新，请刷新后再试。")
    return jsonify(ok=True,version=new_version,template=key)


def editable_fields(data):
    """Yield only user-visible prose, leaving layout and stable IDs intact."""
    yield "个人简介",data,"summary"
    for section, title in (("education","institution"),("workExperience","company"),("personalProjects","name")):
        for item in data.get(section,[]):
            yield item.get(title) or "经历",item,"description"
    for meta in data.get("sectionMeta",[]):
        custom=data.get("customSections",{}).get(meta["key"],{})
        for item in custom.get("items") or []:
            yield item.get("title") or meta["displayName"],item,"description"
    if data.get("additional") is not None:
        yield "专业技能",data["additional"],"technicalSkills"


@app.route("/api/revision/<code>/<version>",methods=["GET","POST"])
def revision(code,version):
    with state() as db:
        row=db.execute("""SELECT folder,template_id FROM items WHERE code=? AND version=? AND selected=1
                          AND status='可预览' AND resume_engine='Resume Matcher'""",(code,version)).fetchone()
    if not row:
        abort(409,description="岗位版本或状态已更新，请刷新后重试。")
    source=Path(row["folder"]).resolve()
    if not source.is_relative_to(tasks.OUTPUT.resolve()) or not CODES.fullmatch(code):
        abort(404)
    style=row["template_id"] or styles.DEFAULT
    upload=request.files.get("pdf")
    if upload is None:
        if style=="uploaded-pdf":
            abort(400,description="请在本地修改这份终稿，再上传新版 PDF。")
        data=json.loads((source/"岗位版.json").read_text(encoding="utf-8"))
        fields=list(editable_fields(data))
        if request.method=="GET":
            return jsonify(fields=[dict(label=label,text="\n".join(value) if isinstance(value,list) else value)
                                   for label,obj,key in fields for value in [obj.get(key) or ""]])
        values=request.get_json().get("fields")
        if not isinstance(values,list) or len(values)!=len(fields) or not all(isinstance(v,str) for v in values):
            abort(400,description="正文字段不完整，请重新打开编辑窗口。")
        changes=[]
        for (label,obj,key),value in zip(fields,values):
            previous=obj.get(key) or ""
            previous="\n".join(previous) if isinstance(previous,list) else previous
            if previous!=value.strip():
                changes.append(dict(section=label,before=previous,after=value.strip()))
            lines=isinstance(obj.get(key),list) or key=="technicalSkills" or (key=="description" and "institution" not in obj)
            obj[key]=[line.strip() for line in value.splitlines() if line.strip()] if lines else value.strip()
    job=get_job(code,fetch_missing=False)
    group=examples.direction(job["title"],job.get("category"))
    parent=tasks.OUTPUT/"简历样例库"/group/code
    parent.mkdir(parents=True,exist_ok=True)
    folder=Path(tempfile.mkdtemp(prefix="revision-",dir=parent))
    try:
        if upload is not None:
            style="uploaded-pdf"
            upload.save(folder/"resume.pdf")
            shutil.copyfile(source/"payload.json",folder/"payload.json")
            result=subprocess.run([str(tasks.DOC_PY),str(ROOT/"resume_styles.py"),str(folder),"--uploaded"],
                                  capture_output=True,timeout=90,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            if result.returncode:
                raise ValueError("请上传可正常打开的一至两页 PDF。")
        else:
            tasks.export_review(folder,data,tasks.DOC_PY,template=style)
        styles.require_job_page_count(folder)
        digest=tasks.digest(folder/"resume.pdf")
        with state() as db:
            changed=db.execute("""UPDATE items SET folder=?,version=?,template_id=?,note=?,stamp=? WHERE code=?
                                  AND selected=1 AND version=? AND status='可预览'""",
                               (str(folder),digest,style,"已上传终稿" if upload is not None else "已在线修改",
                                datetime.now().isoformat(timespec="seconds"),code,version))
            if not changed.rowcount:
                abort(409,description="岗位版本或状态已更新，请重新核对。")
            review=json.loads((folder/"终稿文字.json").read_text(encoding="utf8")) if upload is not None else changes
            if upload is None and (source/"样例.json").is_file():
                earlier=json.loads((source/"样例.json").read_text(encoding="utf8"))
                review=earlier["review"]+review
            master=tasks.PERSONAL/"master.json"
            tasks.save_json(folder/"样例.tmp",dict(code=code,title=job["title"],company=job["company"],description=job["description"],
                master_hash=tasks.digest(master) if master.is_file() else "",region=job["region"],direction=group,
                version=digest,template=style,review=review))
            (folder/"样例.tmp").replace(folder/"样例.json")
    except Exception:
        shutil.rmtree(folder)
        raise
    return jsonify(version=digest)


def execute_one(code,action,template=None):
    archive = None
    attempted = False
    def before_submit():
        nonlocal attempted
        update(code,note="正在提交，等待回执",submit_phase="sending")
        attempted=True
    try:
        percent = 0
        def progress(message, milestone):
            nonlocal percent
            percent = max(percent, milestone)
            update(code,note=message,generation_percent=percent)
        if action in ("generate","regenerate"):
            started=int(time())
            update(code,note="正在读取岗位原文",generation_started=started,generation_percent=1)
        job=get_job(code)
        if not job["active"] or job["deadline"] and job["deadline"]<date.today().isoformat():
            raise tasks.NeedsInput("岗位已下架或超过截止日期。")
        if action in ("generate","regenerate"):
            reusable=action=="generate" and examples.reusable(tasks.OUTPUT,job,template,tasks.PERSONAL/"master.json")
            if reusable:
                folder,example=reusable
                template=example["template"]
                generation_note="复用了已修改终稿 · "+example["title"]
            else:
                folder=tasks.make_resume(job,template=template,progress=progress)
                generation_note=""
            profile=json.loads((folder/"payload.json").read_text(encoding="utf-8"))["profile"]
            subject=f"应聘 {job['title']} - {profile['name']}"
            update(code,status="可预览",note=generation_note,folder=str(folder),version=tasks.digest(folder/"resume.pdf"),
                   resume_engine="Resume Matcher",template_id=template or "",generation_percent=100,
                   generation_seconds=max(1,int(time())-started),
                   channel=job["channel"],recipient=job["recipient"],subject=subject,target_url=job.get("official",job["url"]))
            return
        with state() as db:
            item=db.execute("SELECT * FROM items WHERE code=?",(code,)).fetchone()
        folder=Path(item["folder"])
        pdf=folder/"resume.pdf"
        if not pdf.is_file() or tasks.digest(pdf)!=item["version"]:
            raise tasks.NeedsInput("该版文件已变更，请重新生成并预览。")
        profile=json.loads((folder/"payload.json").read_text(encoding="utf-8"))["profile"]
        job["url"]=job.get("official",job["url"])
        if (job["channel"],job["recipient"],job["url"])!=(item["channel"],item["recipient"],item["target_url"]):
            raise tasks.NeedsInput("招聘渠道发生变化，请重新生成并核对。")
        if job["channel"] not in ("招聘邮箱", "北森网申"):
            raise tasks.NeedsInput("请在招聘原文完成此岗位的申请。")
        archive, record = tasks.archive_submission(job, item, folder)
        pdf = archive/"resume.pdf"
        if job["channel"]=="招聘邮箱":
            status,receipt=tasks.apply_email(job,job["recipient"],profile,pdf,MAIL.copy(),before_submit=before_submit)
        else:
            status,receipt=tasks.apply_site(job,profile,pdf,before_submit=before_submit)
        attempted = True
        tasks.write_submission(archive, record, status, receipt)
        update(code,status=status,receipt=receipt,note="")
    except (Exception,SystemExit) as e:
        if action=="regenerate":
            update(code,status="可预览",note="更新失败，已保留上一版。"+str(e)[:400])
            return
        uncertain=isinstance(e,tasks.Uncertain) or (attempted and not isinstance(e,tasks.NeedsInput))
        status="待核实" if uncertain else "需处理"
        note=str(e)[:500] or "任务未完成"
        if action=="submit" and not isinstance(e,(tasks.NeedsInput,tasks.Uncertain)):
            if uncertain:
                note="提交后未能确认结果。请核对官网或已发送邮件，避免重复投递。"
            elif archive:
                note="提交前中断，未执行最终提交。请检查网页、登录状态或邮箱连接。"
        if archive and record.get("status") not in ("已提交","邮件已发送"):
            try:
                tasks.write_submission(archive,record,status,note)
            except OSError:
                note+=" 归档写入失败，请检查磁盘。"
        update(code,status=status,note=note)


@app.post("/api/batch/<action>")
def batch(action):
    if action not in ("generate","regenerate","submit"):
        abort(404)
    requested=request.get_json()["items"]
    if action=="regenerate" and len(requested)!=1:
        abort(400)
    queued=[]
    with state() as db:
        db.execute("BEGIN IMMEDIATE")
        template=styles.validate_style(request.get_json().get("template",default_template(db))) if action=="generate" else None
        for code,version in requested.items():
            row=db.execute("SELECT * FROM items WHERE code=? AND selected=1",(code,)).fetchone()
            if not row or row["status"] in BUSY:
                continue
            if action=="submit" and (not version or row["version"]!=version or
                    row["resume_engine"]!="Resume Matcher" or row["channel"] not in ("北森网申","招聘邮箱")
                    or row["status"] not in ("可预览","需处理")):
                continue
            if action in ("generate","regenerate"):
                if action=="regenerate":
                    if not version or version!=row["version"] or row["status"]!="可预览":
                        continue
                    template=row["template_id"]
                    if not template or template=="uploaded-pdf":
                        template=default_template(db)
                elif row["version"] and row["status"]=="可预览":
                    continue
                db.execute("""UPDATE items SET status='生成中',note='已排队，等待生成',generation_percent=0,
                           generation_started=0,stamp=? WHERE code=?""",
                           (datetime.now().isoformat(timespec="seconds"),code))
            else:
                db.execute("""UPDATE items SET status='投递中',note='正在准备投递',
                              attempt=lower(hex(randomblob(16))), submit_phase='preparing', stamp=? WHERE code=?""",
                           (datetime.now().isoformat(timespec="seconds"),code))
            queued.append(code)
    for code in queued:
        pool.submit(execute_one,code,action,template)
    return jsonify(queued=len(queued))


@app.get("/api/file/<code>/<version>/<ext>")
def artifact(code,version,ext):
    if ext not in ("pdf","docx") and not re.fullmatch(r"page-\d{3}\.png",ext):
        abort(404)
    with state() as db:
        r=db.execute("SELECT folder FROM items WHERE code=? AND version=?",(code,version)).fetchone()
    if not r or not version:
        abort(404)
    path=((Path(r[0])/"pages"/ext) if ext.startswith("page-") else Path(r[0])/("resume."+ext)).resolve()
    if not path.is_relative_to(tasks.OUTPUT.resolve()) or not path.is_file():
        abort(404)
    return send_file(path,as_attachment=ext=="docx",download_name=code+"."+ext)


@app.get("/api/materials")
def materials_list():
    groups,files=library.grouped_files(tasks.materials())
    return jsonify(groups=groups,files=files,sender=MAIL.get("sender",""))


@app.get("/api/materials/file/<key>")
def material_file(key):
    for path in tasks.materials():
        if library.file_key(path)==key:
            return send_file(path,as_attachment=True)
    abort(404)


@app.post("/api/materials")
def upload():
    f=request.files["file"]
    name=Path(f.filename or "").name
    if Path(name).suffix.lower() not in (".docx",".pdf",".txt",".md",".json") or re.search(r'[<>:"/\\|?*\x00-\x1f]',name) or Path(name).is_reserved():
        abort(400,description="请选择 Word、PDF、文本或 JSON 文件。")
    category=request.form.get("category",library.INBOX)
    project=request.form.get("project","")
    if category not in library.CATALOG or (project and (Path(project).name != project or project in (".","..") or re.search(r'[<>:"/\\|?*\x00-\x1f]',project))):
        abort(400,description="请选择已有的材料分类和项目。")
    group_dir=tasks.PERSONAL/library.SORTED/category
    if project and project not in {e["name"] for e in library.CATALOG[category]} and not (group_dir/project).is_dir():
        abort(400,description="项目目录不存在。")
    folder=group_dir/(project or ("待归类原件" if category==library.INBOX else "新增材料"))
    if folder.resolve()!=folder or ":" in name or name.endswith((".", " ")):
        abort(400,description="材料保存路径无效。")
    folder.mkdir(parents=True,exist_ok=True)
    dest=folder/name
    if dest.exists():
        dest=dest.with_name(dest.stem+"-"+secrets.token_hex(3)+dest.suffix)
    with dest.open("xb") as fp:
        f.save(fp)
    return jsonify(name=dest.name)


@app.post("/api/mail")
def mail():
    b=request.get_json()
    if not b.get("sender"):
        MAIL.clear()
    else:
        if not re.fullmatch(r"[\w.+-]+@[\w.-]+\.\w+",b["sender"]) or not re.fullmatch(r"[\w.-]+",b["host"]):
            raise ValueError("邮箱或 SMTP 服务器地址无效。")
        MAIL.update(sender=b["sender"],host=b["host"],port=int(b.get("port",465)),password=b["password"])
    return jsonify(ok=True)


if __name__=="__main__":
    DATA.mkdir(exist_ok=True)
    if os.name == "nt":
        import msvcrt
        # Keep this handle open for the lifetime of the server.
        instance = (DATA / "workbench.lock").open("a+b")
        try:
            msvcrt.locking(instance.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            sys.exit("Workbench already running or lock unavailable")
    from waitress import create_server
    server=create_server(app,host="127.0.0.1",port=PORT,threads=6)
    init()
    server.run()

