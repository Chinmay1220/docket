"""Build the Docket star schema from the Harris County District Clerk extracts.

Reads  data/raw/Historical_Criminal_(*).txt   (tab-delimited, one row per filing and disposition event)
Writes data/model/*.parquet                    (the tables Power BI imports)

Steps
  1. Load every raw file with DuckDB, all columns as text.
  2. Drop personal fields (names, birth dates, addresses, SPNs) right away.
  3. Decode the clerk's codes (instrument, status, offense level, outcome).
  4. Remove exact duplicates and fold disposition events into one row per filing.
  5. Run data-quality rules on every filing.
  6. Build dimensions, the Cases fact table, monthly pending snapshots and
     supervision terms (one per case number, across all of its filings).

Usage:  python pipeline/02_build_model.py [--window-start 2010-09-01]
"""
import argparse
import datetime as dt
import json
import re
from pathlib import Path

import duckdb
import openpyxl

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
OUT = ROOT / "data" / "model"

# Columns kept from the raw extract. Everything else (defendant name, SPN, date of
# birth, street address, attorney and complainant names, offense report number,
# place of birth) is never loaded into the model.
KEEP = ["cdi", "cas", "fda", "ins", "crt", "cst", "bam", "curr_off", "curr_off_lit",
        "curr_l_d", "aty_coc_lit", "comp_agency", "dispdt", "disposition", "off_dt"]

LEVELS = [  # code, label, group, sort
    ("F C", "Capital felony", "Felony", 1),
    ("F 1", "1st degree felony", "Felony", 2),
    ("F 2", "2nd degree felony", "Felony", 3),
    ("F 3", "3rd degree felony", "Felony", 4),
    ("F S", "State jail felony", "Felony", 5),
    ("F", "Felony, degree missing", "Felony", 6),
    ("M A", "Class A misdemeanor", "Misdemeanor", 7),
    ("M B", "Class B misdemeanor", "Misdemeanor", 8),
    ("M C", "Class C misdemeanor", "Misdemeanor", 9),
    ("M", "Misdemeanor, degree missing", "Misdemeanor", 10),
    ("", "Not recorded", "Not recorded", 11),
]

NEW_CASE = {"MIN", "MID", "FID", "FIN", "COM", "RID", "CAR", "CVI"}
REVOCATION = {"MAJ", "MRP", "MRC"}

# First match wins. Patterns run against the upper-case offense description.
OFFENSE_CATEGORIES = [  # the clerk abbreviates heavily: ASSLT, WPN, DRV W/LIC INV, CRIM MISCH ...
    ("Homicide", r"MURDER|MANSLAUGHTER|HOMICIDE"),
    ("Sexual offense", r"SEX|INDECEN|RAPE|CHILD PORN"),
    ("Robbery", r"ROBBERY|ROBB\b"),
    ("Family violence assault", r"(ASSAULT|ASSLT|ASLT).*(FAM|DATING|HOUSEHOLD)|FAMILY VIOL|CONTINUOUS VIOL|IMPEDE BREATH|STRANG"),
    ("Aggravated assault", r"AGG.*(ASSAULT|ASSLT|ASLT)"),
    ("Assault", r"ASSAULT|ASSLT|ASLT"),
    ("Threats and harassment", r"TERRORISTIC|HARASS|STALK|THREAT"),
    ("DWI", r"INTOX|^DWI|\bDWI\b|\bBAC\b"),
    ("Drug delivery", r"(DEL|MAN|MANUF|DELIVERY|DIST).*(CS|CONTROLLED|MARI|DRUG|PG)"),
    ("Drug possession", r"POSS.*(CS|CONTROLLED|MARI|DRUG|PG|DANG|PARAPH)|MARIJ|MARIH"),
    ("Weapons", r"WEAPON|\bWPN|FIREARM|\bGUN\b|\bUCW\b|CARRYING|CARRY"),
    ("Burglary", r"BURG"),
    ("Theft", r"THEFT|SHOPLIFT|STOLEN|UNAUTH USE|UUMV"),
    ("Fraud and forgery", r"FRAUD|FORG|CREDIT|DEBIT|IDENTIF|FALSE|COUNTERF|TAMPER.*GOV"),
    ("Trespass", r"TRESPASS|CRIM TRES"),
    ("Evading and resisting", r"EVAD|RESIST|FLEE|INTERFER|HINDER|ESCAPE"),
    ("Traffic and license offenses", r"LICENSE|\bLIC\b|W/LIC|DWLI|DWLS|FSGI|FAIL.*(STOP|GIVE|ID)|RECKLESS DRIV|RACING|LEAV.*SCENE"),
    ("Criminal mischief", r"MISCH|GRAFFITI"),
    ("Protective order and bond violations", r"PROTECT|BOND COND|VIOL.*(ORDER|BOND)"),
    ("Prostitution and vice", r"PROSTITUT|SOLICIT|GAMBL|PROMOT"),
    ("Fugitive and out-of-county", r"FUGITIVE|OUT OF COUNTY|OUT OF STATE"),
]

OUTCOME_ORDER = ["Dismissed", "Convicted", "Deferred adjudication", "Probation",
                 "Acquitted", "No bill", "Other or unspecified", "Not disposed"]

STATUS_GROUP = {
    "C": "Closed", "D": "Closed",
    "R": "Post-disposition", "P": "Post-disposition", "Q": "Post-disposition",
    "O": "Post-disposition", "W": "Post-disposition", "V": "Post-disposition", "E": "Post-disposition",
    "A": "Active", "G": "Active", "X": "Active", "M": "Active", "S": "Active", "F": "Active", "T": "Active",
    "I": "Inactive", "B": "Inactive", "Z": "Inactive", "N": "Inactive", "J": "Inactive", "K": "Inactive",
    "L": "Inactive",
}

DQ_RULES = [  # key, rule, what it checks, severity, why it matters
    (1, "Exact duplicate row", "A row identical in every column of the extract. Extra copies are removed.", "High",
     "Duplicates inflate filing counts and clearance rates."),
    (2, "Disposed before filed", "Disposition date is earlier than the filing date.", "High",
     "Produces negative time to disposition and breaks aging."),
    (3, "Offense after filing", "Offense date is later than the filing date.", "High",
     "A case cannot be filed before the offense happened; one of the dates is wrong."),
    (4, "Date in the future", "Filing or disposition date is after the extract date.", "High",
     "Usually a keying error in the year."),
    (5, "Closed without disposition date", "Status says closed, dismissed or on probation, but there is no disposition date.", "High",
     "The case cannot be counted as disposed in any month, so it drops out of clearance and pending counts."),
    (6, "Disposition date without outcome", "A disposition date exists but the outcome is blank.", "Medium",
     "Counts as disposed but cannot be classified."),
    (7, "Offense not recorded", "No offense code on the case.", "Medium",
     "The case cannot be placed in an offense level or category."),
    (8, "Level does not match court", "Felony offense in a misdemeanor court or the reverse.", "Low",
     "Can be legitimate after a charge reduction, but worth a check with the clerk."),
    (9, "Offense degree missing", "Felony or misdemeanor recorded without its degree or class.", "Low",
     "Degree drives sentencing ranges and OCA reporting categories."),
    (10, "No attorney on disposed case", "A disposed new case has no defense attorney recorded.", "Low",
     "Defendants may waive counsel, but appointment data feeds indigent defense reporting."),
    (11, "Non-specific outcome", "Outcome recorded as 'Unknown' or a generic 'case disposed'.", "Low",
     "Disposition type is required for OCA's disposition categories."),
    (12, "Conflicting same-day outcomes", "Two different outcomes recorded for one case on the same date, e.g. 'Case disposed' and 'Dism other'.", "Medium",
     "The outcome is ambiguous. The model keeps the more specific one."),
]

LATER_EVENT_GROUPS = [  # (group, pattern) first match wins; sort follows list order
    ("Completed", r"DEFERRED ADJUDICATION TERMINATED|PROBATION TERMINAT|DEFENDANT DISCHARGED|EARLY TERM"),
    ("Revoked or adjudicated", r"REVOK|ADJUDICATED"),
    ("Ended unsatisfactorily", r"UNSATISF"),
]
# Any event that ends a supervision term. Revocations are usually recorded on the
# motion-to-revoke/adjudicate filing (MAJ/MRP), not on the original case filing, so
# supervision endings are looked up by case number across all of a case's filings.
SUPERVISION_END = "|".join(pat for _, pat in LATER_EVENT_GROUPS)
REVOKED = LATER_EVENT_GROUPS[1][1]


def ordinal(n: int) -> str:
    suffix = "th" if 11 <= n % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def agency_name(raw: str) -> str:
    """Short chart labels: 'SHERIFF'S DEPARTMENT HARRIS COUNTY' -> 'Harris Co. Sheriff', etc."""
    fixed = {
        "SHERIFF'S DEPARTMENT HARRIS COUNTY": "Harris Co. Sheriff",
        "DEPARTMENT OF PUBLIC SAFETY": "Texas DPS",
    }
    if raw in fixed:
        return fixed[raw]
    words = raw.replace("PRECINCT", "PCT").split()
    small = {"of", "and", "the"}
    name = " ".join(w.lower() if w.lower() in small and i else w.capitalize() for i, w in enumerate(words))
    name = re.sub(r"\bPolice Department\b|\bPd\b", "PD", name)
    return re.sub(r"\bPct\b\.?", "Pct.", name)


def read_code_sheets(path: Path):
    """Return (instrument code -> literal, status code -> literal) from the clerk's dictionary."""
    wb = openpyxl.load_workbook(path, read_only=True)
    instruments, statuses = {}, {}
    for ws in wb.worksheets:
        rows = [[(str(c).strip() if c is not None else "") for c in r] for r in ws.iter_rows(values_only=True)]
        codes = {r[0] for r in rows if r}
        if {"MIN", "FID", "MAJ"} <= codes:
            instruments = {r[0]: r[1].title() for r in rows[1:] if r and r[0]}
        if any("HAS OPEN SETTINGS" in " ".join(r) for r in rows):
            statuses = {r[0]: r[2].capitalize() if len(r) > 2 and r[2] else r[1] for r in rows[1:] if r and r[0]}
    return instruments, statuses


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--window-start", default="2010-09-01",
                    help="first day of the reporting window (FY2011). Older filings stay in the Cases table so "
                         "their dispositions and pending status count inside the window.")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)

    raw_files = sorted(RAW.glob("Historical_Criminal_(*).txt"))
    if not raw_files:
        raise SystemExit("No raw files. Run pipeline/01_download.py first.")
    stamp_file = RAW / "extract_date.txt"
    as_of = (dt.datetime.strptime(stamp_file.read_text().strip(), "%Y%m%d").date()
             if stamp_file.exists() else dt.date.today())
    # Report through the last complete month so charts do not end on a partial month.
    report_end = as_of.replace(day=1) - dt.timedelta(days=1)
    instruments, statuses = read_code_sheets(RAW / "Weekly_Hist Crim Rec Layout-Data Dict.xlsx")

    con = duckdb.connect()
    con.execute("SET preserve_insertion_order = false")
    files_sql = ", ".join(f"'{p.as_posix()}'" for p in raw_files)
    cols = ", ".join(KEEP)

    # 1-2. Load, keeping only non-personal columns. quote='' because the clerk's
    # files are plain tab-delimited text with stray quote characters in literals.
    # row_hash covers every column (personal ones included) so exact duplicates can be
    # detected without keeping those columns.
    con.execute(f"""
        CREATE TABLE raw AS
        SELECT {cols}, hash(rc) AS row_hash
        FROM read_csv([{files_sql}], delim='\t', header=true, all_varchar=true,
                      quote='', escape='', strict_mode=false,
                      ignore_errors=true, store_rejects=true) rc
    """)
    rows_read = con.execute("SELECT count(*) FROM raw").fetchone()[0]
    rejects = con.execute("SELECT count(*) FROM reject_errors").fetchone()[0]

    # 3. Typed, trimmed rows.
    con.execute(f"""
        CREATE TABLE typed AS
        SELECT
            trim(cas)                                   AS case_number,
            trim(cdi)                                   AS cdi,
            try_cast(trim(crt) AS INTEGER)              AS court_number,
            try_cast(nullif(trim(fda), '') AS DATE)     AS filed_date,
            try_cast(nullif(trim(dispdt), '') AS DATE)  AS disposed_date,
            try_cast(nullif(trim(off_dt), '') AS DATE)  AS offense_date,
            upper(trim(ins))                            AS ins,
            upper(trim(cst))                            AS cst,
            try_cast(nullif(trim(bam), '') AS BIGINT)   AS bond_amount,
            nullif(trim(curr_off), '')                  AS offense_code,
            nullif(regexp_replace(trim(curr_off_lit), '\\s+', ' ', 'g'), '') AS offense,
            CASE WHEN trim(curr_l_d) IN ('M A','M B','M C','F 1','F 2','F 3','F S','F C')
                 THEN trim(curr_l_d)
                 ELSE coalesce(left(trim(curr_l_d), 1), '') END AS level_code,
            nullif(trim(aty_coc_lit), '')               AS attorney_connection,
            nullif(regexp_replace(trim(comp_agency), '\\s+', ' ', 'g'), '') AS agency,
            nullif(nullif(trim(disposition), ''), 'NULL') AS disposition,
            row_hash
        FROM raw
        WHERE try_cast(nullif(trim(fda), '') AS DATE) IS NOT NULL
    """)
    no_filing_date = rows_read - con.execute("SELECT count(*) FROM typed").fetchone()[0]

    # 4a. Exact duplicates (identical in every raw column): keep one copy.
    con.execute("""
        CREATE TABLE events AS
        SELECT *, row_number() OVER (PARTITION BY row_hash ORDER BY case_number) AS copy_no FROM typed
    """)

    # 4b. The extract has one row per disposition EVENT, not per case: a deferred
    # adjudication or probation case gets a second row when supervision ends
    # (completed, revoked, adjudicated). Fold events into one row per case filing:
    # the first event is the case's disposition; the last later-dated event is kept
    # as "later event". Generic outcomes ('CASE DISPOSED') lose ties to specific ones.
    case_key = "case_number, ins, filed_date, court_number, offense_code"
    generic = "upper(coalesce(disposition, '')) IN ('CASE DISPOSED', 'UNKNOWN', 'DISPOSED')"
    con.execute(f"""
        CREATE TABLE ranked AS
        SELECT *,
            row_number() OVER w_asc AS event_no,
            count(*) OVER w_all AS n_events,
            first_value(disposition) OVER w_desc AS last_disposition,
            first_value(disposed_date) OVER w_desc AS last_disposed_date
        FROM events WHERE copy_no = 1
        WINDOW w_asc AS (PARTITION BY {case_key} ORDER BY disposed_date NULLS LAST, {generic}, disposition NULLS LAST),
               w_desc AS (PARTITION BY {case_key} ORDER BY disposed_date DESC NULLS LAST, {generic}, disposition NULLS LAST),
               w_all AS (PARTITION BY {case_key})
    """)
    con.execute(f"""
        CREATE TABLE conflicts AS
        SELECT DISTINCT {case_key} FROM events
        WHERE copy_no = 1 AND disposed_date IS NOT NULL
        GROUP BY {case_key}, disposed_date HAVING count(DISTINCT disposition) > 1
    """)
    event_rows_folded = con.execute("SELECT count(*) FROM ranked WHERE event_no > 1").fetchone()[0]

    # 4c. How each supervision term ended: the latest completion, revocation or
    # unsatisfactory-termination event on the case number, from any of its filings.
    con.execute(f"""
        CREATE TABLE supervision_end AS
        SELECT case_number, disposition AS end_event, disposed_date AS end_date
        FROM (
            SELECT case_number, disposition, disposed_date,
                row_number() OVER (PARTITION BY case_number
                                   ORDER BY disposed_date DESC,
                                            regexp_matches(upper(disposition), '{REVOKED}') DESC,
                                            disposition) AS rn
            FROM events
            WHERE copy_no = 1 AND disposed_date IS NOT NULL
              AND regexp_matches(upper(disposition), '{SUPERVISION_END}')
        ) WHERE rn = 1
    """)

    # Lookup tables built in Python, registered as DuckDB tables.
    level_rows = [(i + 1, code, label, group, sort) for i, (code, label, group, sort) in enumerate(LEVELS)]
    con.execute("CREATE TABLE dim_level(level_key INT, level_code VARCHAR, label VARCHAR, grp VARCHAR, sort INT)")
    con.executemany("INSERT INTO dim_level VALUES (?,?,?,?,?)", level_rows)

    con.execute("CREATE TABLE status_map(code VARCHAR, status VARCHAR, grp VARCHAR)")
    status_codes = sorted(set(statuses) | set(STATUS_GROUP))
    con.executemany("INSERT INTO status_map VALUES (?,?,?)",
                    [(c, statuses.get(c, c), STATUS_GROUP.get(c, "Unknown")) for c in status_codes])

    # 4b. Row-level enrichment and data-quality flags.
    con.execute(f"""
        CREATE TABLE cases AS
        SELECT r.*,
            CASE WHEN r.court_number BETWEEN 1 AND 99 THEN 'Misdemeanor'
                 WHEN r.court_number >= 100 THEN 'Felony' ELSE 'Unknown' END AS court_division,
            CASE WHEN r.ins IN ({",".join(f"'{c}'" for c in sorted(NEW_CASE))}) THEN 'New case'
                 WHEN r.ins IN ({",".join(f"'{c}'" for c in sorted(REVOCATION))}) THEN 'Motion to revoke or adjudicate'
                 ELSE 'Other proceeding' END AS filing_type,
            coalesce(s.grp, 'Unknown') AS status_group,
            l.grp AS level_group,
            CASE WHEN r.ins IN ({",".join(f"'{c}'" for c in sorted(NEW_CASE))})
                      AND se.end_date > r.disposed_date THEN se.end_event
                 WHEN r.n_events > 1 AND r.last_disposed_date > r.disposed_date
                 THEN r.last_disposition END AS later_event,
            (k.case_number IS NOT NULL) AS same_day_conflict
        FROM ranked r
        LEFT JOIN status_map s ON s.code = r.cst
        LEFT JOIN dim_level l ON l.level_code = r.level_code
        LEFT JOIN conflicts k USING ({case_key})
        LEFT JOIN supervision_end se ON se.case_number = r.case_number
        WHERE r.event_no = 1
    """)
    con.execute(f"""
        CREATE TABLE flagged AS
        SELECT *,
            false                                                                 AS dq1,
            (disposed_date < filed_date)                                          AS dq2,
            (offense_date > filed_date)                                           AS dq3,
            (filed_date > DATE '{as_of}' OR disposed_date > DATE '{as_of}')       AS dq4,
            (disposed_date IS NULL AND status_group IN ('Closed','Post-disposition')) AS dq5,
            (disposed_date IS NOT NULL AND disposition IS NULL)                   AS dq6,
            (offense_code IS NULL)                                                AS dq7,
            (level_group IN ('Felony','Misdemeanor') AND court_division IN ('Felony','Misdemeanor')
                AND level_group <> court_division)                                AS dq8,
            (level_code IN ('F','M'))                                             AS dq9,
            (filing_type = 'New case' AND disposed_date IS NOT NULL
                AND attorney_connection IS NULL)                                  AS dq10,
            (upper(disposition) IN ('UNKNOWN','CASE DISPOSED','DISPOSED'))        AS dq11,
            same_day_conflict                                                     AS dq12
        FROM cases
    """)
    dq_cols = [f"dq{k}" for k, *_ in DQ_RULES]
    issue_sum = " + ".join(f"coalesce({c}::INT, 0)" for c in dq_cols)

    # Data-quality fact: flagged records by rule, filing month and court. Rule 1 (exact
    # duplicates) is counted on the raw event rows; the others on folded case rows.
    window = f"filed_date BETWEEN DATE '{args.window_start}' AND DATE '{report_end}'"
    union = " UNION ALL ".join(
        [f"SELECT 1 AS rule_key, date_trunc('month', filed_date)::DATE AS filed_month, "
         f"coalesce(court_number, -1) AS court_key FROM events WHERE copy_no > 1 AND {window}"] +
        [f"SELECT {k}, date_trunc('month', filed_date)::DATE, coalesce(court_number, -1) "
         f"FROM flagged WHERE {c} AND {window}"
         for (k, *_), c in zip(DQ_RULES, dq_cols) if k != 1])
    con.execute(f"""
        COPY (SELECT rule_key AS "Rule Key", filed_month AS "Filed Month", court_key AS "Court Key",
                     count(*)::BIGINT AS "Flagged"
              FROM ({union}) GROUP BY ALL ORDER BY ALL)
        TO '{(OUT / "dq_issues.parquet").as_posix()}' (FORMAT parquet)
    """)
    duplicates_removed = con.execute(
        f"SELECT count(*) FROM events WHERE copy_no > 1 AND {window}").fetchone()[0]

    con.execute(f"CREATE TABLE clean AS SELECT *, ({issue_sum}) AS dq_issues FROM flagged")

    # 5. Dimensions ---------------------------------------------------------------
    def to_parquet(sql: str, name: str):
        con.execute(f"COPY ({sql}) TO '{(OUT / name).as_posix()}' (FORMAT parquet)")

    # Courts
    courts = con.execute("SELECT DISTINCT court_number FROM clean WHERE court_number IS NOT NULL").fetchall()
    court_rows = [(-1, "Unknown court", "Unknown court", None, "Unknown", "Unknown", 9999)]
    for (n,) in courts:
        if n <= 99:
            court_rows.append((n, f"County Criminal Court at Law No. {n}", f"County Ct. {n}", n,
                               "Misdemeanor", "County Criminal Court at Law", n))
        else:
            court_rows.append((n, f"{ordinal(n)} District Court", f"{ordinal(n)} District", n, "Felony",
                               "Criminal District Court", n))
    con.execute("CREATE TABLE dim_court(k INT, name VARCHAR, short VARCHAR, num INT, division VARCHAR, ctype VARCHAR, sort INT)")
    con.executemany("INSERT INTO dim_court VALUES (?,?,?,?,?,?,?)", court_rows)
    to_parquet("""SELECT k AS "Court Key", name AS "Court", short AS "Court Short", num AS "Court Number",
                         division AS "Division", ctype AS "Court Type", sort AS "Court Sort" FROM dim_court""",
               "courts.parquet")

    to_parquet("""SELECT level_key AS "Level Key", label AS "Offense Level", grp AS "Level Group",
                         sort AS "Level Sort" FROM dim_level""", "offense_levels.parquet")

    # Offenses: one row per offense code, most common description wins.
    cat_case = "CASE " + " ".join(
        f"WHEN regexp_matches(upper(offense), '{pat}') THEN '{name}'" for name, pat in OFFENSE_CATEGORIES
    ) + " ELSE 'Other' END"
    con.execute(f"""
        CREATE TABLE dim_offense AS
        WITH counts AS (
            SELECT offense_code, offense, count(*) AS n
            FROM clean WHERE offense_code IS NOT NULL GROUP BY offense_code, offense),
        lit AS (
            SELECT *, row_number() OVER (PARTITION BY offense_code ORDER BY n DESC, offense) AS rk FROM counts)
        SELECT row_number() OVER (ORDER BY offense_code)::INT AS offense_key, offense_code,
               coalesce(offense, 'Offense ' || offense_code) AS offense,
               {cat_case.replace('upper(offense)', "upper(coalesce(offense, ''))")} AS category
        FROM lit WHERE rk = 1
        UNION ALL SELECT -1, NULL, 'Not recorded', 'Not recorded'
    """)
    to_parquet("""SELECT offense_key AS "Offense Key", offense_code AS "Offense Code", offense AS "Offense",
                         category AS "Offense Category" FROM dim_offense""", "offenses.parquet")

    # Dispositions -> outcome groups
    con.execute(f"""
        CREATE TABLE dim_disp AS
        WITH d AS (SELECT DISTINCT disposition FROM clean WHERE disposition IS NOT NULL),
        g AS (
            SELECT disposition,
              CASE
                WHEN upper(disposition) LIKE 'DISM%' THEN 'Dismissed'
                WHEN upper(disposition) LIKE '%NO BILL%' THEN 'No bill'
                WHEN regexp_matches(upper(disposition), 'ACQ|NOT GUILTY BY|FOUND NOT GUILTY') THEN 'Acquitted'
                WHEN regexp_matches(upper(disposition), 'DEFER|DEF ADJ|DADJ') THEN 'Deferred adjudication'
                WHEN regexp_matches(upper(disposition), 'PROBATION|SHOCK PROB|UNSATISFACTORY TERM') THEN 'Probation'
                WHEN regexp_matches(upper(disposition), 'CONVICT|GUILTY|NOLO|JURY VERDICT|COMMITTED TO') THEN 'Convicted'
                ELSE 'Other or unspecified' END AS outcome,
              CASE WHEN regexp_matches(upper(disposition), 'JURY VERDICT|JURY TRIAL|ACQ|BENCH TRIAL|MISTRIAL')
                        AND upper(disposition) NOT LIKE '%NO JURY%' THEN 'Yes' ELSE 'No' END AS trial
            FROM d)
        SELECT row_number() OVER (ORDER BY disposition)::INT AS disp_key, disposition, outcome, trial FROM g
        UNION ALL SELECT -1, 'Not disposed', 'Not disposed', 'No'
        UNION ALL SELECT -2, 'Disposition not recorded', 'Other or unspecified', 'No'
    """)
    order_case = "CASE outcome " + " ".join(f"WHEN '{o}' THEN {i + 1}" for i, o in enumerate(OUTCOME_ORDER)) + " END"
    to_parquet(f"""SELECT disp_key AS "Disposition Key", disposition AS "Disposition", outcome AS "Outcome",
                          {order_case} AS "Outcome Sort", trial AS "Went to Trial" FROM dim_disp""",
               "dispositions.parquet")

    # Later events (what happened after deferred adjudication or probation)
    grp_case = "CASE " + " ".join(
        f"WHEN regexp_matches(upper(later_event), '{pat}') THEN '{g}'" for g, pat in LATER_EVENT_GROUPS
    ) + " ELSE 'Other' END"
    sort_case = "CASE grp " + " ".join(
        f"WHEN '{g}' THEN {i + 1}" for i, (g, _) in enumerate(LATER_EVENT_GROUPS)) + " ELSE 9 END"
    con.execute(f"""
        CREATE TABLE dim_later AS
        WITH e AS (SELECT DISTINCT later_event FROM clean WHERE later_event IS NOT NULL)
        SELECT row_number() OVER (ORDER BY later_event)::INT AS later_key, later_event, {grp_case} AS grp FROM e
        UNION ALL SELECT -1, 'No end recorded', 'No end recorded'
    """)
    to_parquet(f"""SELECT later_key AS "Later Event Key", later_event AS "Later Event",
                          grp AS "Later Event Group",
                          CASE WHEN later_key = -1 THEN 5 ELSE {sort_case} END AS "Later Event Sort"
                   FROM dim_later""", "later_events.parquet")

    # Statuses
    con.execute("""CREATE TABLE dim_status AS SELECT row_number() OVER (ORDER BY code)::INT AS status_key, code, status, grp
                   FROM status_map UNION ALL SELECT -1, NULL, 'Not recorded', 'Unknown'""")
    to_parquet("""SELECT status_key AS "Status Key", code AS "Status Code", status AS "Case Status",
                         grp AS "Status Group" FROM dim_status""", "statuses.parquet")

    # Attorneys
    con.execute("""
        CREATE TABLE dim_atty AS
        WITH a AS (SELECT DISTINCT attorney_connection FROM clean WHERE attorney_connection IS NOT NULL)
        SELECT row_number() OVER (ORDER BY attorney_connection)::INT AS atty_key, attorney_connection,
          CASE WHEN regexp_matches(upper(attorney_connection), 'PUBLIC DEFENDER') THEN 'Public defender'
               WHEN regexp_matches(upper(attorney_connection), 'HIRED|RETAINED') THEN 'Hired attorney'
               WHEN regexp_matches(upper(attorney_connection), 'APPOINT|MAC|TEMPORARY') THEN 'Court-appointed attorney'
               ELSE 'Other' END AS atty_type
        FROM a
        UNION ALL SELECT -1, 'None recorded', 'None recorded'
    """)
    to_parquet("""SELECT atty_key AS "Attorney Key", attorney_connection AS "Attorney Connection",
                         atty_type AS "Attorney Type",
                         CASE atty_type WHEN 'Court-appointed attorney' THEN 1 WHEN 'Public defender' THEN 2
                              WHEN 'Hired attorney' THEN 3 WHEN 'Other' THEN 4 ELSE 5 END AS "Attorney Type Sort"
                  FROM dim_atty""", "attorneys.parquet")

    # Agencies: top 12 by volume keep a readable name, the rest fold into "Other agencies".
    top = [a for (a,) in con.execute(f"""
        SELECT agency FROM clean WHERE agency IS NOT NULL AND filed_date >= DATE '{args.window_start}'
        GROUP BY agency ORDER BY count(*) DESC, agency LIMIT 12""").fetchall()]
    con.execute("CREATE TABLE agency_names(agency VARCHAR, nice VARCHAR)")
    con.executemany("INSERT INTO agency_names VALUES (?, ?)", [(a, agency_name(a)) for a in top])
    con.execute("""
        CREATE TABLE dim_agency AS
        WITH all_agencies AS (SELECT DISTINCT agency FROM clean WHERE agency IS NOT NULL)
        SELECT row_number() OVER (ORDER BY x.agency)::INT AS agency_key, x.agency,
               coalesce(n.nice, 'Other agencies') AS agency_group
        FROM all_agencies x LEFT JOIN agency_names n USING (agency)
        UNION ALL SELECT -1, 'Not recorded', 'Not recorded'
    """)
    to_parquet("""SELECT agency_key AS "Agency Key", agency AS "Agency (as recorded)",
                         agency_group AS "Agency" FROM dim_agency""", "agencies.parquet")

    # Filing types (instrument codes)
    con.execute("CREATE TABLE dim_ins(ins_key INT, code VARCHAR, literal VARCHAR, ftype VARCHAR)")
    codes = sorted(c for (c,) in con.execute("SELECT DISTINCT ins FROM clean WHERE ins <> ''").fetchall())
    ins_rows = []
    for i, c in enumerate(codes, start=1):
        ftype = "New case" if c in NEW_CASE else "Motion to revoke or adjudicate" if c in REVOCATION else "Other proceeding"
        ins_rows.append((i, c, instruments.get(c, c), ftype))
    ins_rows.append((-1, None, "Not recorded", "Other proceeding"))
    con.executemany("INSERT INTO dim_ins VALUES (?,?,?,?)", ins_rows)
    to_parquet("""SELECT ins_key AS "Filing Type Key", code AS "Instrument Code", literal AS "Instrument",
                         ftype AS "Filing Type",
                         CASE ftype WHEN 'New case' THEN 1 WHEN 'Motion to revoke or adjudicate' THEN 2 ELSE 3 END
                           AS "Filing Type Sort"
                  FROM dim_ins""", "filing_types.parquet")

    # Calendar (Texas state fiscal year runs Sep 1 - Aug 31; OCA reports by fiscal year).
    start = dt.date.fromisoformat(args.window_start)
    con.execute(f"""
        CREATE TABLE cal AS
        SELECT d::DATE AS d FROM range(DATE '{start}', DATE '{report_end}' + INTERVAL 1 DAY, INTERVAL 1 DAY) t(d)
    """)
    to_parquet("""
        SELECT d AS "Date", year(d) AS "Year", month(d) AS "Month Number",
               date_trunc('month', d)::DATE AS "Month", strftime(d, '%b') AS "Month Name",
               (year(d) + CASE WHEN month(d) >= 9 THEN 1 ELSE 0 END) AS "Fiscal Year Number",
               'FY' || (year(d) + CASE WHEN month(d) >= 9 THEN 1 ELSE 0 END)::VARCHAR AS "Fiscal Year",
               'FY' || lpad(((year(d) + CASE WHEN month(d) >= 9 THEN 1 ELSE 0 END) % 100)::VARCHAR, 2, '0') AS "FY"
        FROM cal ORDER BY d""", "calendar.parquet")

    # Cases fact ---------------------------------------------------------------------
    to_parquet(f"""
        SELECT
            c.filed_date                                    AS "Filed Date",
            c.disposed_date                                 AS "Disposed Date",
            coalesce(c.court_number, -1)                    AS "Court Key",
            coalesce(l.level_key, (SELECT level_key FROM dim_level WHERE level_code = '')) AS "Level Key",
            coalesce(o.offense_key, -1)                     AS "Offense Key",
            CASE WHEN c.disposed_date IS NULL THEN -1 ELSE coalesce(d.disp_key, -2) END AS "Disposition Key",
            coalesce(s.status_key, -1)                      AS "Status Key",
            coalesce(a.atty_key, -1)                        AS "Attorney Key",
            coalesce(g.agency_key, -1)                      AS "Agency Key",
            coalesce(i.ins_key, -1)                         AS "Filing Type Key",
            coalesce(le.later_key, -1)                      AS "Later Event Key",
            c.bond_amount                                   AS "Bond Amount",
            CASE WHEN c.disposed_date >= c.filed_date
                 THEN date_diff('day', c.filed_date, c.disposed_date) END AS "Days to Disposition",
            CASE WHEN c.disposed_date IS NULL AND c.status_group IN ('Active','Inactive')
                 THEN 1 ELSE 0 END                          AS "Is Pending",
            CASE WHEN c.disposed_date IS NULL AND c.status_group IN ('Active','Inactive')
                 THEN date_diff('day', c.filed_date, DATE '{as_of}') END AS "Pending Age Days",
            c.dq_issues                                     AS "DQ Issues"
        FROM clean c
        LEFT JOIN dim_level l   ON l.level_code = c.level_code
        LEFT JOIN dim_offense o ON o.offense_code = c.offense_code
        LEFT JOIN dim_disp d    ON d.disposition = c.disposition
        LEFT JOIN dim_status s  ON s.code = c.cst
        LEFT JOIN dim_atty a    ON a.attorney_connection = c.attorney_connection
        LEFT JOIN dim_agency g  ON g.agency = c.agency
        LEFT JOIN dim_ins i     ON i.code = c.ins
        LEFT JOIN dim_later le  ON le.later_event = c.later_event
        WHERE c.filed_date <= DATE '{as_of}'
    """, "cases.parquet")

    # Pending snapshots: new cases open at each month end (uses every year downloaded,
    # so cases filed before the fact window still count while they are open).
    con.execute(f"""
        CREATE TABLE month_ends AS
        SELECT (date_trunc('month', d) + INTERVAL 1 MONTH - INTERVAL 1 DAY)::DATE AS m
        FROM range(DATE '{start}', DATE '{report_end}', INTERVAL 1 MONTH) t(d)
    """)
    to_parquet(f"""
        WITH open_cases AS (
            SELECT filed_date, disposed_date, coalesce(court_number, -1) AS court_key, l.level_key
            FROM clean c LEFT JOIN dim_level l ON l.level_code = c.level_code
            WHERE filing_type = 'New case' AND NOT coalesce(dq2, false) AND NOT coalesce(dq4, false)
              AND (disposed_date IS NOT NULL OR status_group IN ('Active','Inactive')))
        SELECT m AS "Month End", court_key AS "Court Key", level_key AS "Level Key",
               CASE WHEN date_diff('day', filed_date, m) <= 90  THEN '0 to 90 days'
                    WHEN date_diff('day', filed_date, m) <= 180 THEN '91 to 180 days'
                    WHEN date_diff('day', filed_date, m) <= 365 THEN '181 to 365 days'
                    ELSE 'Over 1 year' END AS "Age Bucket",
               CASE WHEN date_diff('day', filed_date, m) <= 90  THEN 1
                    WHEN date_diff('day', filed_date, m) <= 180 THEN 2
                    WHEN date_diff('day', filed_date, m) <= 365 THEN 3
                    ELSE 4 END AS "Age Bucket Sort",
               count(*)::BIGINT AS "Cases"
        FROM month_ends JOIN open_cases
          ON open_cases.filed_date <= month_ends.m
         AND (open_cases.disposed_date IS NULL OR open_cases.disposed_date > month_ends.m)
        GROUP BY ALL
    """, "pending_snapshot.parquet")

    # Supervision terms, one row per case number. When deferred adjudication or probation
    # is revoked, the clerk overwrites the ORIGINAL filing's disposition (often to
    # 'CONVICTION-PLEA OF GUILTY') and the supervision sentence survives only on the
    # motion-to-revoke/adjudicate filing. Reading new-case rows alone would therefore
    # mostly see terms that were never revoked. Here a term is found on ANY filing of the
    # case number, and its ending is the latest end-of-supervision event after it.
    not_start = f"{SUPERVISION_END}|MODIFIED|TERMED"
    groups_case = "CASE " + " ".join(
        f"WHEN regexp_matches(upper(e.end_event), '{pat}') THEN '{g}'" for g, pat in LATER_EVENT_GROUPS) + " END"
    sort_case_end = "CASE " + " ".join(
        f"WHEN regexp_matches(upper(e.end_event), '{pat}') THEN {i + 1}"
        for i, (_, pat) in enumerate(LATER_EVENT_GROUPS)) + " END"
    to_parquet(f"""
        WITH starts AS (
            SELECT case_number, disposed_date, court_number, level_code,
                CASE WHEN regexp_matches(upper(disposition), 'DEFER|DEF ADJ|DADJ') THEN 'Deferred adjudication'
                     ELSE 'Probation' END AS sentence,
                row_number() OVER (PARTITION BY case_number ORDER BY disposed_date, disposition) AS rn
            FROM events
            WHERE copy_no = 1 AND disposed_date IS NOT NULL AND disposed_date <= DATE '{as_of}'
              AND regexp_matches(upper(disposition), 'DEFER|DEF ADJ|DADJ|PROBATION|SHOCK PROB')
              AND NOT regexp_matches(upper(disposition), '{not_start}'))
        SELECT s.disposed_date AS "Sentence Date", s.sentence AS "Sentence",
               CASE s.sentence WHEN 'Deferred adjudication' THEN 1 ELSE 2 END AS "Sentence Sort",
               coalesce(s.court_number, -1) AS "Court Key",
               coalesce(l.level_key, (SELECT level_key FROM dim_level WHERE level_code = '')) AS "Level Key",
               CASE WHEN e.end_date > s.disposed_date THEN {groups_case} ELSE 'No end recorded' END AS "Ending",
               CASE WHEN e.end_date > s.disposed_date THEN {sort_case_end} ELSE 9 END AS "Ending Sort",
               CASE WHEN e.end_date > s.disposed_date
                    THEN date_diff('day', s.disposed_date, e.end_date) END AS "Days to End"
        FROM starts s
        LEFT JOIN supervision_end e USING (case_number)
        LEFT JOIN dim_level l ON l.level_code = s.level_code
        WHERE s.rn = 1
    """, "supervision.parquet")

    con.execute("CREATE TABLE dq_rules(k INT, rule VARCHAR, what VARCHAR, sev VARCHAR, sev_sort INT, why VARCHAR)")
    con.executemany("INSERT INTO dq_rules VALUES (?,?,?,?,?,?)",
                    [(k, r, w, s, {"High": 1, "Medium": 2, "Low": 3}[s], y) for k, r, w, s, y in DQ_RULES])
    to_parquet("""SELECT k AS "Rule Key", rule AS "Rule", what AS "What It Checks", sev AS "Severity",
                         sev_sort AS "Severity Sort", why AS "Why It Matters" FROM dq_rules""", "dq_rules.parquet")

    meta = {
        "extract_date": as_of.isoformat(),
        "raw_files": [p.name for p in raw_files],
        "rows_read": rows_read,
        "rows_rejected_by_parser": rejects,
        "rows_without_filing_date": no_filing_date,
        "duplicates_removed_in_fact_window": duplicates_removed,
        "later_event_rows_folded": event_rows_folded,
        "window_start": args.window_start,
        "report_end": report_end.isoformat(),
    }
    to_parquet(f"""SELECT DATE '{as_of}' AS "Extract Date", {rows_read}::BIGINT AS "Rows Read",
                          {duplicates_removed}::BIGINT AS "Exact Duplicates" """, "meta.parquet")
    (OUT / "build_summary.json").write_text(json.dumps(meta, indent=2))

    # Console summary ------------------------------------------------------------------
    print(json.dumps(meta, indent=2))
    print(con.execute(f"""
        SELECT count(*) AS fact_rows,
               count(*) FILTER (WHERE filing_type = 'New case') AS new_cases,
               count(*) FILTER (WHERE dq_issues > 0) AS rows_with_issues
        FROM clean WHERE filed_date >= DATE '{args.window_start}'""").fetchall())
    print(con.execute(f"""
        WITH t AS (
            SELECT "Sentence", "Ending", count(*) AS terms
            FROM '{(OUT / "supervision.parquet").as_posix()}'
            WHERE "Sentence Date" BETWEEN DATE '{args.window_start}' AND DATE '2021-08-31'
            GROUP BY ALL)
        SELECT *, round(100.0 * terms / sum(terms) OVER (PARTITION BY "Sentence"), 1) AS pct
        FROM t ORDER BY 1, 3 DESC""").df().to_string(index=False))
    for f in sorted(OUT.glob("*.parquet")):
        n = con.execute(f"SELECT count(*) FROM '{f.as_posix()}'").fetchone()[0]
        print(f"  {f.name:28s} {n:>10,} rows  {f.stat().st_size / 1e6:7.1f} MB")


if __name__ == "__main__":
    main()
