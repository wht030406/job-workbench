"""Read saved filters, apply search criteria and format a catalogue row."""
import json
from collections import defaultdict

from jobradar.normalize import normalize_degree

from .runtime import DAY, FILTERS


def read_filters(args):
    cfg = json.loads(FILTERS.read_text(encoding="utf-8-sig"))
    for name in cfg:
        value = getattr(args, name, None)
        if value is not None:
            cfg[name] = value
    return cfg


def degree_label(raw):
    return normalize_degree(raw) or raw


def degree_clause(db, selected):
    wanted = {degree_label(raw) for raw in selected}
    values = [raw for (raw,) in db.execute("SELECT DISTINCT degree FROM jobs")
              if raw and degree_label(raw) in wanted]
    return ("degree IN (" + ",".join("?" for _ in values) + ")" if values else "0"), values


def search(db, cfg):
    clauses, params = ["active=1", "(deadline='' OR deadline>=?)"], [DAY]
    for key, column in {"regions":"region","cities":"city","categories":"category","types":"kind",
                        "keywords":"title","graduations":"graduation"}.items():
        values = cfg.get(key, [])
        if values:
            clauses.append("("+" OR ".join(f"instr(lower({column}),lower(?))>0" for _ in values)+")")
            params.extend(values)
    if cfg.get("degrees"):
        clause, values = degree_clause(db, cfg["degrees"])
        clauses.append(clause)
        params.extend(values)
    for term in cfg.get("exclude", []):
        clauses.append("instr(lower(title),lower(?))=0")
        params.append(term)
    if cfg.get("posted_since"):
        clauses.append("posted>=?")
        params.append(cfg["posted_since"])
    if not cfg.get("include_unknown_pay", True):
        clauses.append("low IS NOT NULL")
    thresholds = defaultdict(list)
    for unit, minimum in cfg.get("salary_min", {}).items():
        currency, period = unit.split("/")
        thresholds[currency].append((period, minimum))
    for currency, floors in thresholds.items():
        comparisons = " OR ".join("(period=? AND low>=?)" for _ in floors)
        clauses.append(f"(low IS NULL OR currency!=? OR {comparisons})")
        params.append(currency)
        for period, minimum in floors:
            params.extend((period, minimum))
    sizes = cfg.get("sizes", [])
    if sizes:
        clauses.append("COALESCE(s.size,'规模未知') IN ("+",".join("?" for _ in sizes)+")")
        params.extend(sizes)
    sql = "SELECT jobs.*,COALESCE(s.size,'规模未知') AS size FROM jobs LEFT JOIN company_sizes s ON s.employer=jobs.company WHERE " + " AND ".join(clauses)
    sql += " ORDER BY first DESC, observed DESC, posted DESC, company, title, code"
    return db.execute(sql, params)


def display(row):
    d = dict(row)
    d["region"] = {"HK":"香港","CN":"大陆"}[row["region"]]
    unit = {"monthly":"月","daily":"日","hourly":"时","yearly":"年","weekly":"周"}.get(row["period"], row["period"])
    if row["low"] is None:
        d["pay"] = "未披露"
    else:
        high = f"–{row['high']:g}" if row["high"] not in (None, row["low"]) else ""
        d["pay"] = f"{row['currency']} {row['low']:g}{high}/{unit}"
    return d
