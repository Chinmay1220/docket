"""Export the web dashboard's data: small JSON summaries computed from the Parquet model.

Every number mirrors a DAX measure in the Power BI report (pipeline/03_generate_pbip.py), so the web
version and the .pbix agree. Only counts, rates and medians leave this script: no case-level rows.

Usage:  python pipeline/04_export_web.py            (writes web/data/)
"""
import json
import time
from datetime import date
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "data" / "model"
OUT = ROOT / "web" / "data"

SUPERVISION_LAST_FY = 2021  # same cut-off as the report: terms sentenced later have not had time to end
MAIN_LEVELS = ["Capital felony", "1st degree felony", "2nd degree felony", "3rd degree felony",
               "State jail felony", "Class A misdemeanor", "Class B misdemeanor"]
OUTCOMES = ["Dismissed", "Convicted", "Deferred adjudication", "Probation", "Acquitted", "No bill",
            "Other or unspecified"]
ENDINGS = ["Completed", "Revoked or adjudicated", "Ended unsatisfactorily", "No end recorded"]
AGE_BUCKETS = ["0 to 90 days", "91 to 180 days", "181 to 365 days", "Over 1 year"]
DIVISIONS = {"all": None, "felony": "Felony", "misdemeanor": "Misdemeanor"}
TOP_OFFENSES = 25

con = duckdb.connect()
P = lambda name: f"'{(MODEL / name).as_posix()}'"  # noqa: E731


def setup():
    con.execute(f"CREATE TABLE cal AS SELECT * FROM {P('calendar.parquet')}")
    con.execute(f"""
        CREATE TABLE f AS
        SELECT ft."Filing Type" AS ftype, co.Division AS div, co."Court Short" AS court, co."Court Sort" AS court_sort,
               lv."Offense Level" AS lvl, o.Offense AS offense, o."Offense Category" AS cat, ag.Agency AS agency,
               d.Outcome AS outcome, atty."Attorney Type" AS att, atty."Attorney Type Sort" AS att_sort,
               c."Days to Disposition" AS days, c."DQ Issues" AS dq,
               fc."Fiscal Year Number" AS ffy, fc.Month AS fmonth,
               dc."Fiscal Year Number" AS dfy, dc.Month AS dmonth
        FROM {P('cases.parquet')} c
        LEFT JOIN {P('filing_types.parquet')} ft USING ("Filing Type Key")
        LEFT JOIN {P('courts.parquet')} co USING ("Court Key")
        LEFT JOIN {P('offense_levels.parquet')} lv USING ("Level Key")
        LEFT JOIN {P('offenses.parquet')} o USING ("Offense Key")
        LEFT JOIN {P('agencies.parquet')} ag USING ("Agency Key")
        LEFT JOIN {P('dispositions.parquet')} d USING ("Disposition Key")
        LEFT JOIN {P('attorneys.parquet')} atty USING ("Attorney Key")
        LEFT JOIN cal fc ON fc.Date = c."Filed Date"
        LEFT JOIN cal dc ON dc.Date = c."Disposed Date"
    """)
    con.execute(f"""
        CREATE TABLE pend AS
        SELECT p."Month End" AS month_end, date_trunc('month', p."Month End")::DATE AS month,
               cal."Fiscal Year Number" AS fy, co.Division AS div, co."Court Short" AS court,
               p."Age Bucket" AS age, p.Cases AS cases
        FROM {P('pending_snapshot.parquet')} p
        JOIN cal ON cal.Date = p."Month End"
        LEFT JOIN {P('courts.parquet')} co USING ("Court Key")
    """)
    con.execute(f"""
        CREATE TABLE sup AS
        SELECT s.Sentence AS sentence, s."Sentence Sort" AS sentence_sort, s.Ending AS ending,
               cal."Fiscal Year Number" AS fy, co.Division AS div
        FROM {P('supervision.parquet')} s
        JOIN cal ON cal.Date = s."Sentence Date"
        LEFT JOIN {P('courts.parquet')} co USING ("Court Key")
        WHERE cal."Fiscal Year Number" <= {SUPERVISION_LAST_FY}
    """)
    con.execute(f"""
        CREATE TABLE dq AS
        SELECT q."Rule Key" AS rule_key, cal."Fiscal Year Number" AS fy, co.Division AS div, q.Flagged AS flagged
        FROM {P('dq_issues.parquet')} q
        JOIN cal ON cal.Date = q."Filed Month"
        LEFT JOIN {P('courts.parquet')} co USING ("Court Key")
    """)


def rows(sql: str):
    return con.execute(sql).fetchall()


def one(sql: str):
    return con.execute(sql).fetchone()


def rate(n, d, digits=4):
    return round(n / d, digits) if d else None


def num(x):
    return None if x is None else (round(x, 1) if isinstance(x, float) else x)


def where(*parts):
    parts = [p for p in parts if p]
    return "WHERE " + " AND ".join(parts) if parts else ""


def ctx(fy, div, fy_col):
    """SQL conditions for a fiscal-year and division selection."""
    return [f"{fy_col} = {fy}" if fy else None, f"div = '{div}'" if div else None]


# Filters that match the DAX measures: NEW = new cases only; IN_WINDOW = date inside the Calendar.
FILED = "ftype = 'New case' AND ffy IS NOT NULL"
DISPOSED = "ftype = 'New case' AND dfy IS NOT NULL"
MOTIONS = "ftype = 'Motion to revoke or adjudicate' AND ffy IS NOT NULL"
FELONY, MISDEMEANOR = "div = 'Felony'", "div = 'Misdemeanor'"


def outcome_mix(group_sql: str, cond: list, key_order=None):
    """Disposed cases by (group, outcome) -> {group: {outcome: count}}."""
    out = {}
    for g, o, n in rows(f"SELECT {group_sql}, outcome, COUNT(*) FROM f {where(DISPOSED, *cond)} GROUP BY ALL"):
        out.setdefault(g, {})[o] = n
    keys = key_order or sorted(out)
    return [{"name": k, "outcomes": out.get(k, {})} for k in keys if k in out]


def last_month_end(cond: list):
    return one(f"SELECT MAX(month_end) FROM pend {where(*cond)}")[0]


def combo(fy, div):
    """Everything on the pages that depends on the fiscal-year and division selection."""
    cf, cd = ctx(fy, div, "ffy"), ctx(fy, div, "dfy")
    filed = one(f"SELECT COUNT(*) FROM f {where(FILED, *cf)}")[0]
    disposed, median, within = one(f"""
        SELECT COUNT(*), MEDIAN(days), COUNT(*) FILTER (WHERE days <= 180) FROM f {where(DISPOSED, *cd)}""")
    by_outcome = dict(rows(f"SELECT outcome, COUNT(*) FROM f {where(DISPOSED, *cd)} GROUP BY 1"))
    felony = one(f"SELECT COUNT(*) FROM f {where(FILED, *cf, FELONY)}")[0]
    misd = one(f"SELECT COUNT(*) FROM f {where(FILED, *cf, MISDEMEANOR)}")[0]
    motions = one(f"SELECT COUNT(*) FROM f {where(MOTIONS, *cf)}")[0]

    # Pending: sum of the snapshot at the latest month end in the selection.
    cp = ctx(fy, div, "fy")
    end = last_month_end(cp)
    pending, over1y = one(f"""
        SELECT COALESCE(SUM(cases), 0), COALESCE(SUM(cases) FILTER (WHERE age = 'Over 1 year'), 0)
        FROM pend {where(*cp, f"month_end = DATE '{end}'" if end else "FALSE")}""")

    # Supervision terms (sentenced through FY2021).
    cs = ctx(fy, div, "fy")
    sup = {}
    for s, e, n in rows(f"SELECT sentence, ending, COUNT(*) FROM sup {where(*cs)} GROUP BY ALL"):
        sup.setdefault(s, {})[e] = n
    ended = sum(n for s in sup.values() for e, n in s.items() if e != "No end recorded")
    completed = sum(s.get("Completed", 0) for s in sup.values())

    # Data quality.
    cq = ctx(fy, div, "fy")
    dups = one(f"SELECT COALESCE(SUM(flagged), 0) FROM dq {where('rule_key = 1', *cq)}")[0]
    checked, with_issues = one(f"""
        SELECT COUNT(*), COUNT(*) FILTER (WHERE dq > 0) FROM f {where('ffy IS NOT NULL', *cf)}""")
    checked, with_issues = checked + dups, with_issues + dups
    flagged = dict(rows(f"SELECT rule_key, SUM(flagged) FROM dq {where(*cq)} GROUP BY 1"))

    lv_in = ", ".join(f"'{x}'" for x in MAIN_LEVELS)
    level_filed = dict(rows(f"SELECT lvl, COUNT(*) FROM f {where(FILED, *cf, f'lvl IN ({lv_in})')} GROUP BY 1"))
    level_median = dict(rows(f"SELECT lvl, MEDIAN(days) FROM f {where(DISPOSED, *cd, f'lvl IN ({lv_in})')} GROUP BY 1"))
    level_mix = {r["name"]: r["outcomes"] for r in outcome_mix("lvl", [*cd, f"lvl IN ({lv_in})"], MAIN_LEVELS)}

    # Courts: filed, disposed, clearance, pending at the period end, % over 1 year, median days.
    court_rows = {}
    for c, s, d_ in rows(f"SELECT DISTINCT court, court_sort, div FROM f WHERE court <> 'Unknown court'"):
        court_rows[c] = {"court": c, "sort": s, "division": d_, "filed": 0, "disposed": 0, "pending": 0, "over1y": 0}
    for c, n in rows(f"SELECT court, COUNT(*) FROM f {where(FILED, *cf)} GROUP BY 1"):
        if c in court_rows:
            court_rows[c]["filed"] = n
    for c, n, m in rows(f"SELECT court, COUNT(*), MEDIAN(days) FROM f {where(DISPOSED, *cd)} GROUP BY 1"):
        if c in court_rows:
            court_rows[c]["disposed"], court_rows[c]["median"] = n, num(m)
    if end:
        for c, n, o in rows(f"""SELECT court, SUM(cases), COALESCE(SUM(cases) FILTER (WHERE age = 'Over 1 year'), 0)
                               FROM pend {where(*cp, f"month_end = DATE '{end}'")} GROUP BY 1"""):
            if c in court_rows:
                court_rows[c]["pending"], court_rows[c]["over1y"] = int(n), int(o)
    courts = []
    for r in sorted(court_rows.values(), key=lambda r: r["sort"]):
        if not (r["filed"] or r["disposed"] or r["pending"]):
            continue  # the court did not exist in this period
        if div and r["division"] != div:
            continue
        courts.append({"court": r["court"], "division": r["division"], "filed": r["filed"],
                       "disposed": r["disposed"], "clearance": rate(r["disposed"], r["filed"]),
                       "pending": r["pending"], "over1y_pct": rate(r["over1y"], r["pending"]),
                       "median": r.get("median")})

    top = rows(f"""
        WITH filed AS (SELECT offense, cat, COUNT(*) AS n FROM f {where(FILED, *cf)} GROUP BY ALL),
             disp AS (SELECT offense, cat, COUNT(*) AS d, MEDIAN(days) AS m,
                             COUNT(*) FILTER (WHERE outcome = 'Dismissed') AS dis
                      FROM f {where(DISPOSED, *cd)} GROUP BY ALL)
        SELECT filed.offense, filed.cat, filed.n, disp.m, disp.dis, disp.d
        FROM filed LEFT JOIN disp USING (offense, cat)
        ORDER BY filed.n DESC, filed.offense LIMIT {TOP_OFFENSES}""")

    att_sorted = [a for a, _ in sorted(rows("SELECT DISTINCT att, att_sort FROM f WHERE att <> 'Other'"), key=lambda r: r[1])]

    return {
        "kpi": {
            "filed": filed, "disposed": disposed, "clearance": rate(disposed, filed),
            "pending": int(pending), "over1y": int(over1y), "over1y_pct": rate(over1y, pending),
            "median": num(median), "within180": rate(within, disposed),
            "felony": felony, "misdemeanor": misd, "motions": motions,
            "dismissal": rate(by_outcome.get("Dismissed", 0), disposed),
            "conviction": rate(by_outcome.get("Convicted", 0) + by_outcome.get("Probation", 0), disposed),
            "deferred": rate(by_outcome.get("Deferred adjudication", 0), disposed),
            "supervision_completed": rate(completed, ended),
            "records_checked": checked, "records_with_issues": with_issues,
            "issue_rate": rate(with_issues, checked), "duplicates": int(dups),
            "period_end": str(end) if end else None,
        },
        "levels": [{"name": lv, "filed": level_filed.get(lv, 0), "median": num(level_median.get(lv)),
                    "outcomes": level_mix.get(lv, {})} for lv in MAIN_LEVELS],
        "categories": [{"name": c, "filed": n} for c, n in rows(f"""
            SELECT cat, COUNT(*) FROM f {where(FILED, *cf, "cat NOT IN ('Not recorded', 'Fugitive and out-of-county')")}
            GROUP BY 1 ORDER BY 2 DESC""")],
        "agencies": [{"name": a, "filed": n} for a, n in rows(f"""
            SELECT agency, COUNT(*) FROM f {where(FILED, *cf)} GROUP BY 1 ORDER BY 2 DESC""")],
        "offenses": [{"name": o, "category": c, "filed": n, "median": num(m), "dismissal": rate(dis or 0, d)}
                     for o, c, n, m, dis, d in top],
        "courts": courts,
        "attorney": outcome_mix("att", [*cd, "att <> 'Other'"], att_sorted),
        "supervision": [{"name": s, "endings": sup[s]} for s in ["Deferred adjudication", "Probation"] if s in sup],
        "rules_flagged": {str(k): int(v) for k, v in flagged.items()},
    }


def division_series(div):
    """Monthly and fiscal-year series for one division (all years: fiscal-year charts highlight the selection)."""
    d = [f"div = '{div}'"] if div else []
    months = [str(m) for m, in rows("SELECT DISTINCT Month FROM cal ORDER BY 1")]
    filed = dict(rows(f"SELECT fmonth, COUNT(*) FROM f {where(FILED, *d)} GROUP BY 1"))
    disp = dict(rows(f"SELECT dmonth, COUNT(*) FROM f {where(DISPOSED, *d)} GROUP BY 1"))
    pending = {}
    for m, a, n in rows(f"SELECT month, age, SUM(cases) FROM pend {where(*d)} GROUP BY ALL"):
        pending.setdefault(str(m), {})[a] = int(n)
    md = lambda x: date.fromisoformat(x)  # noqa: E731
    monthly = {
        "month": months,
        "filed": [filed.get(md(m), 0) for m in months],
        "disposed": [disp.get(md(m), 0) for m in months],
        "pending": [sum(pending.get(m, {}).values()) for m in months],
        "pending_age": {a: [pending.get(m, {}).get(a, 0) for m in months] for a in AGE_BUCKETS},
    }
    fys = [y for y, in rows("SELECT DISTINCT \"Fiscal Year Number\" FROM cal ORDER BY 1")]
    f_fy = dict(rows(f"SELECT ffy, COUNT(*) FROM f {where(FILED, *d)} GROUP BY 1"))
    d_fy = dict(rows(f"SELECT dfy, COUNT(*) FROM f {where(DISPOSED, *d)} GROUP BY 1"))
    divs = [div] if div else ["Felony", "Misdemeanor"]
    filed_div, median_div = {}, {}
    for y, dv, n in rows(f"SELECT ffy, div, COUNT(*) FROM f {where(FILED, *d)} GROUP BY ALL"):
        filed_div.setdefault(dv, {})[y] = n
    for y, dv, m in rows(f"SELECT dfy, div, MEDIAN(days) FROM f {where(DISPOSED, *d)} GROUP BY ALL"):
        median_div.setdefault(dv, {})[y] = m
    mix = {}
    for y, o, n in rows(f"SELECT dfy, outcome, COUNT(*) FROM f {where(DISPOSED, *d)} GROUP BY ALL"):
        mix.setdefault(o, {})[y] = n
    dups = dict(rows(f"SELECT fy, SUM(flagged) FROM dq {where('rule_key = 1', *d)} GROUP BY 1"))
    chk = {y: (n, i) for y, n, i in rows(f"""
        SELECT ffy, COUNT(*), COUNT(*) FILTER (WHERE dq > 0) FROM f {where('ffy IS NOT NULL', *d)} GROUP BY 1""")}
    by_fy = {
        "fy": fys,
        "clearance": [rate(d_fy.get(y, 0), f_fy.get(y, 0)) for y in fys],
        "filed_by_division": {dv: [filed_div.get(dv, {}).get(y, 0) for y in fys] for dv in divs},
        "median_by_division": {dv: [num(median_div.get(dv, {}).get(y)) for y in fys] for dv in divs},
        "outcomes": {o: [mix.get(o, {}).get(y, 0) for y in fys] for o in OUTCOMES if o in mix},
        "issue_rate": [rate(chk.get(y, (0, 0))[1] + int(dups.get(y, 0)), chk.get(y, (0, 0))[0] + int(dups.get(y, 0)))
                       for y in fys],
    }
    return {"monthly": monthly, "by_fy": by_fy}


def main():
    t0 = time.time()
    OUT.mkdir(parents=True, exist_ok=True)
    setup()
    summary = json.loads((MODEL / "build_summary.json").read_text(encoding="utf-8"))
    fys = [y for y, in rows("SELECT DISTINCT \"Fiscal Year Number\" FROM cal ORDER BY 1")]
    report_end = date.fromisoformat(summary["report_end"])
    rules = [{"key": k, "rule": r, "severity": s, "what": w, "why": y} for k, r, s, w, y in rows(f"""
        SELECT "Rule Key", Rule, Severity, "What It Checks", "Why It Matters" FROM {P('dq_rules.parquet')}
        ORDER BY "Severity Sort", "Rule Key" """)]
    meta = {
        "as_of": report_end.strftime("%b %d, %Y").replace(" 0", " "),
        "extract_date": summary["extract_date"],
        "rows_read": summary["rows_read"],
        "fiscal_years": fys,
        "latest_fy_partial": report_end.month != 8,
        "latest_fy_months": f"Sep to {report_end.strftime('%b %Y')}",
        "divisions": {k: v or "All" for k, v in DIVISIONS.items()},
        "rules": rules,
        "supervision_last_fy": SUPERVISION_LAST_FY,
    }
    files = {"meta.json": meta}
    for key, div in DIVISIONS.items():
        files[f"series-{key}.json"] = division_series(div)
        for fy in [None, *fys]:
            files[f"fy-{fy or 'all'}-{key}.json"] = combo(fy, div)
    total = 0
    for name, obj in files.items():
        text = json.dumps(obj, separators=(",", ":"), default=str)
        (OUT / name).write_text(text, encoding="utf-8")
        total += len(text)
    print(f"wrote {len(files)} files, {total / 1024:.0f} KB, in {time.time() - t0:.0f}s -> {OUT}")
    k = files["fy-all-all.json"]["kpi"]
    print("all years:", {x: k[x] for x in ["filed", "disposed", "clearance", "pending", "median"]})
    k = files["fy-2012-all.json"]["kpi"]
    print("FY2012:  ", {x: k[x] for x in ["filed", "disposed", "clearance", "pending", "median"]})


if __name__ == "__main__":
    main()
