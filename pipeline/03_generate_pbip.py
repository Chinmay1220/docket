"""Generate the Docket Power BI Project (PBIP) from code.

Writes powerbi/Docket.pbip with
  Docket.SemanticModel/  TMDL: tables over data/model/*.parquet, relationships, DAX measures
  Docket.Report/         PBIR: theme, 7 pages, every visual as its own visual.json

and docs/data_dictionary.md. Open powerbi/Docket.pbip in Power BI Desktop and click
Refresh to load the data.

Usage:  python pipeline/03_generate_pbip.py [--style NAME] [--out DIR]

Styles: navyrail (default), cards, editorial, sidebar, band; designed backgrounds: mist, midnight,
hero; themed: lavender, indigo, graphite, violet, gold. Same data, pages and charts in every style.
"""
import json
import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODEL_DATA = ROOT / "data" / "model"
PBI = ROOT / "powerbi"
NAME = "Docket"
SM = PBI / f"{NAME}.SemanticModel"
RPT = PBI / f"{NAME}.Report"

# ----------------------------------------------------------------------------------
# Palette (dataviz reference palette, validated: categorical adjacent CVD dE >= 11.8)
# ----------------------------------------------------------------------------------
INK, INK_2, INK_3 = "#191919", "#666666", "#9c9c9c"
SURFACE, PAGE, HAIRLINE, GRID = "#FFFFFF", "#F7F7F5", "#E6E6E3", "#EFEFEF"
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
AGE_RAMP = ["#84b9f3", "#338ced", "#1b64be", "#0e3d7e"]  # ordinal blue, validated
OUTCOME_COLORS = {
    "Dismissed": SERIES[0], "Convicted": SERIES[1], "Deferred adjudication": SERIES[2],
    "Probation": SERIES[3], "Acquitted": SERIES[4], "No bill": SERIES[5],
    "Other or unspecified": INK_3,
}
DIVISION_COLORS = {"Felony": SERIES[0], "Misdemeanor": SERIES[1]}
ENDING_COLORS = {"Completed": SERIES[0], "Revoked or adjudicated": SERIES[1],
                 "Ended unsatisfactorily": SERIES[2], "No end recorded": "#d4d4d4"}
AGE_BUCKETS = ["0 to 90 days", "91 to 180 days", "181 to 365 days", "Over 1 year"]

# Visual styles. Same data, pages and charts; different page chrome. Pick with --style.
STYLES = {
    # White cards on a warm gray page, filters top right.
    "cards": dict(page=PAGE, card=SURFACE, border=True, radius=8, divider=False, header="top", kpi="row",
                  rail=0, accent=False),
    # White page, no boxes: hairline under each title, one accent color, gray for context.
    "editorial": dict(page=SURFACE, card=None, border=False, radius=0, divider=True, header="top", kpi="plain",
                      rail=0, accent=True),
    # Notion-style app: left rail with page navigation and filters, bordered cards on white.
    "sidebar": dict(page=SURFACE, card=SURFACE, border=True, radius=10, divider=False, header="rail", kpi="tiles",
                    rail=216, accent=False, rail_bg="#F4F3F0"),
    # Dark navy band holding the title, filters and headline numbers; soft cards below.
    "band": dict(page=PAGE, card=SURFACE, border=False, radius=10, divider=False, header="band", kpi="band",
                 rail=0, accent=False, band="#1B2438", band_ink="#FFFFFF", band_ink_2="#AEB8CA", band_line="#34405A"),
}
# Designed styles: each page gets a generated background image (gradient, glow, header panel or
# rail, and a rounded card with a soft shadow behind every chart); visuals sit on it transparently.
_DESIGNED = dict(card=None, border=False, radius=0, divider=False, pad=(12, 16), kpi="tiles")
STYLES.update({
    # Light: cool-to-warm gradient, soft blue glow, white floating cards. One accent color.
    "mist": dict(_DESIGNED, page="#F8F6F2", header="top", rail=0, accent=True, bg=dict(
        page=("#EEF3FA", "#FAF8F5"), glow=[(0.05, -0.08, 0.45, "#D5E4F8", 200), (0.98, 1.05, 0.35, "#F6E9DC", 160)],
        card="#FFFFFF", card_border="#E4E9F0", radius=16, shadow=(16, 10, 4))),
    # Dark: deep navy gradient and slate cards; dark-mode steps of the same palette.
    "midnight": dict(_DESIGNED, page="#0E1626", header="top", rail=0, accent=False, dark=True, bg=dict(
        page=("#0A111F", "#121C30"), glow=[(0.92, -0.1, 0.45, "#1C3B70", 150)],
        card="#162034", card_border="#24344F", radius=16, shadow=(110, 12, 4), shadow_color="#03060D")),
    # App: dark navy rail with page navigation and filters beside a light content area.
    "navyrail": dict(_DESIGNED, page="#F4F6F9", header="rail", rail=216, accent=True,
                     rail_ink="#FFFFFF", rail_ink_2="#AFBBD0", bg=dict(
        page=("#F0F4F9", "#F9F8F5"), rail=("#15203A", "#1F2E52"), glow=[(0.4, -0.1, 0.4, "#DCE7F7", 180)],
        card="#FFFFFF", card_border="#E4E9F0", radius=16, shadow=(16, 10, 4))),
    # Hero: deep blue header panel with a dot pattern; headline tiles float over its lower edge.
    "hero": dict(_DESIGNED, page="#F5F6F9", header="band", rail=0, accent=False, band_h=140,
                 band_ink="#FFFFFF", band_ink_2="#BCC8E2", bg=dict(
        page=("#F2F4F8", "#F8F7F4"), hero=("#18284F", "#2C4C8F"), pattern=True,
        card="#FFFFFF", card_border="#E4E9F0", radius=16, shadow=(18, 12, 5))),
})
# Themed styles. Each brings its own palette ("pal"): text inks, gridlines, a categorical order led
# by the theme's hue, an ordinal age ramp and the clearance-chart colors. Every palette was run
# through the dataviz validator on its own card surface (categorical: lightness band, chroma,
# adjacent CVD and normal-vision separation, contrast; ramps: --ordinal). All pass.
STYLES.update({
    # Lavender: light lilac page, purple corner mark, white rounded cards, pill page navigation.
    "lavender": dict(_DESIGNED, page="#F6F3FD", header="pills", rail=0, accent=True, title_x=78,
                     corner="triangle",
                     nav=dict(on=("#6A4CE2", "0D", "#FFFFFF"), off=("#FFFFFF", "0D", "#4B3A8C"),
                              hover=("#EEE9FC", "0D"), outline="#D6CCF6"),
                     pal=dict(ink=("#1E1B3A", "#6B6789", "#A19DBA"), hairline="#E9E4F7", grid="#F0EDF8",
                              series=["#6a4ce2", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#257de0",
                                      "#ec4647"],
                              age=["#ad9bf2", "#8a70ec", "#6a4ce2", "#3d2a8f"], context="#CFC8E6", none="#DCD7EA",
                              clear_ok="#6a4ce2", clear_bad="#f47230", bad_name="Orange"),
                     bg=dict(page=("#F1EDFC", "#FBFAFF"), glow=[(0.98, -0.05, 0.4, "#E4DAFB", 170)],
                             sweep="#E9E1FB", card="#FFFFFF", card_border="#ECE7F9", radius=18,
                             shadow=(18, 12, 4), shadow_color="#3B2A7A")),
    # Indigo: near-black indigo, filters and page links in an inset panel on the left, icon tiles.
    "indigo": dict(_DESIGNED, page="#100E2E", header="rail", rail=216, accent=True, dark=True, icons="square",
                   rail_ink="#FFFFFF", rail_ink_2="#A9A5D6",
                   nav=dict(on=("#8A7EF5", "70D", "#FFFFFF"), off=("#FFFFFF", "100D", "#A9A5D6"),
                            hover=("#FFFFFF", "92D"), outline=None),
                   pal=dict(ink=("#EDEBFF", "#A9A5D6", "#6F6BA3"), hairline="#2E2B66", grid="#26235A",
                            series=["#8a7ef5", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#338ced",
                                    "#eb6263"],
                            age=["#4a43b8", "#6a5fe0", "#8f85f5", "#c3bdfa"], context="#4E4A84", none="#36326E",
                            clear_ok="#8a7ef5", clear_bad="#e76624", bad_name="Orange"),
                   bg=dict(page=("#0B0A24", "#15123A"), glow=[(0.95, -0.1, 0.45, "#2A2475", 150)],
                           rail_panel=True, card="#1A1846", card_border="#2B2862", radius=14,
                           shadow=(120, 12, 4), shadow_color="#04030F")),
    # Graphite: charcoal fading to teal-gray, translucent cards, mint accent, pill track, sparkline tiles.
    "graphite": dict(_DESIGNED, page="#1A1D1E", header="pills", rail=0, accent=True, dark=True, upper=True,
                     spark=True, track=True,
                     nav=dict(on=("#E9EDED", "0D", "#141617"), off=("#FFFFFF", "100D", "#AEB5B7"),
                              hover=("#FFFFFF", "90D"), outline=None),
                     pal=dict(ink=("#F1F3F3", "#A9B1B3", "#6E7779"), hairline="#2E3335", grid="#2A2F31",
                              series=["#34b593", "#e76624", "#338ced", "#d28e05", "#e24d8b", "#0aac23", "#9887ef",
                                      "#eb6263"],
                              age=["#1d6a5a", "#2c9a82", "#4fcfae", "#a8eedb"], context="#5E6668", none="#3A4042",
                              clear_ok="#5E6668", clear_bad="#e76624", bad_name="Orange", spark="#3C4547"),
                     bg=dict(page=("#101213", "#3E4D4E"), card="#1B1E1F", card_alpha=225, card_border="#272B2D",
                             radius=18, shadow=(90, 14, 5), shadow_color="#050606")),
    # Violet: deep violet with a periwinkle corner sweep, periwinkle-led palette, icon tiles.
    "violet": dict(_DESIGNED, page="#18123F", header="top", rail=0, accent=True, dark=True, icons="square",
                   corner="sweep",
                   pal=dict(ink=("#EEEDFF", "#ABA8E0", "#6F6BAE"), hairline="#342C7A", grid="#2E276E",
                            series=["#7c80f7", "#e24d8b", "#d28e05", "#00a888", "#338ced", "#e76624", "#0aac23",
                                    "#eb6263"],
                            age=["#4a4fc4", "#6266e6", "#8589f8", "#b8bafc"], context="#544E98", none="#3D3684",
                            clear_ok="#7c80f7", clear_bad="#e24d8b", bad_name="Pink"),
                   bg=dict(page=("#140F3A", "#1E1752"), sweep="#2C2885", card="#241D5E", card_border="#2F2770",
                           radius=14, shadow=(110, 12, 4), shadow_color="#07041A")),
    # Gold: warm black, gold accent on gray, dark rail with a gold wave, round icon badges.
    "gold": dict(_DESIGNED, page="#121211", header="rail", rail=200, accent=True, dark=True, icons="round",
                 rail_ink="#F3EFE6", rail_ink_2="#9C968A",
                 nav=dict(on=("#C28E2E", "78D", "#F2D28E"), off=("#FFFFFF", "100D", "#9C968A"),
                          hover=("#FFFFFF", "93D"), outline=None),
                 pal=dict(ink=("#F3EFE6", "#A9A396", "#716B5F"), hairline="#302D27", grid="#2A2823",
                          series=["#c28e2e", "#338ced", "#e76624", "#00a888", "#9887ef", "#e24d8b", "#0aac23",
                                  "#eb6263"],
                          age=["#6e5019", "#a07624", "#d9a441", "#f2d28e"], context="#5C5850", none="#3A372F",
                          clear_ok="#5C5850", clear_bad="#c28e2e", bad_name="Gold"),
                 bg=dict(page=("#0E0E0D", "#191816"), glow=[(0.98, -0.08, 0.35, "#3A2E14", 140)],
                         rail=("#141413", "#1B1A17"), rail_line="#2A2720", wave=("#C28E2E", "#6E5019"),
                         card="#1E1D1A", card_border="#2E2B25", radius=18, shadow=(110, 12, 4),
                         shadow_color="#000000")),
})
STYLE = "cards"
S = STYLES[STYLE]
CONTEXT_GRAY = "#BDBDBD"  # accent styles: series that give context rather than the story


def use_palette():
    """Swap to the dataviz reference palette's dark steps (validated on the #162034 card surface),
    or to a themed style's own palette."""
    global INK, INK_2, INK_3, SURFACE, PAGE, HAIRLINE, GRID, SERIES, AGE_RAMP, CONTEXT_GRAY
    global OUTCOME_COLORS, DIVISION_COLORS, ENDING_COLORS
    none = "#3A4760"
    if "pal" in S:
        p = S["pal"]
        INK, INK_2, INK_3 = p["ink"]
        SURFACE, PAGE, HAIRLINE, GRID = S["bg"]["card"], S["page"], p["hairline"], p["grid"]
        SERIES, AGE_RAMP, CONTEXT_GRAY, none = p["series"], p["age"], p["context"], p["none"]
    else:
        INK, INK_2, INK_3 = "#EEF1F6", "#9AA6B8", "#6B778A"
        SURFACE, PAGE, HAIRLINE, GRID = S["bg"]["card"], S["page"], "#22314B", "#1F2B40"
        SERIES = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"]
        AGE_RAMP = ["#1757ac", "#2370cd", "#519ced", "#9dc8f7"]  # dark ordinal: older is brighter
    OUTCOME_COLORS = {"Dismissed": SERIES[0], "Convicted": SERIES[1], "Deferred adjudication": SERIES[2],
                      "Probation": SERIES[3], "Acquitted": SERIES[4], "No bill": SERIES[5],
                      "Other or unspecified": INK_3}
    DIVISION_COLORS = {"Felony": SERIES[0], "Misdemeanor": SERIES[1]}
    ENDING_COLORS = {"Completed": SERIES[0], "Revoked or adjudicated": SERIES[1],
                     "Ended unsatisfactorily": SERIES[2], "No end recorded": none}


# ==================================================================================
# Semantic model (TMDL)
# ==================================================================================
def col(name, dtype, *, hidden=False, fmt=None, sort_by=None, key=False, date=False, category=None):
    return dict(name=name, dtype=dtype, hidden=hidden, fmt=fmt, sort_by=sort_by, key=key, date=date,
                category=category)


def q(name: str) -> str:
    """Quote a TMDL object name when needed."""
    return f"'{name}'" if any(ch in name for ch in " .=:'%()#/") else name


TABLES = {
    "Cases": dict(
        file="cases.parquet",
        desc="One row per criminal case filing in Harris County district and county criminal courts, filed since 2000 (later supervision events folded in). Personal fields removed.",
        cols=[
            col("Filed Date", "dateTime", hidden=True, date=True),
            col("Disposed Date", "dateTime", hidden=True, date=True),
            col("Court Key", "int64", hidden=True), col("Level Key", "int64", hidden=True),
            col("Offense Key", "int64", hidden=True), col("Disposition Key", "int64", hidden=True),
            col("Status Key", "int64", hidden=True), col("Attorney Key", "int64", hidden=True),
            col("Agency Key", "int64", hidden=True), col("Filing Type Key", "int64", hidden=True),
            col("Later Event Key", "int64", hidden=True),
            col("Bond Amount", "int64", fmt="\\$#,0"),
            col("Days to Disposition", "int64", fmt="#,0"),
            col("Is Pending", "int64", hidden=True),
            col("Pending Age Days", "int64", fmt="#,0"),
            col("DQ Issues", "int64", fmt="0"),
        ]),
    "Calendar": dict(
        file="calendar.parquet", date_table=True,
        desc="Daily calendar. Fiscal Year follows the Texas state fiscal year (Sep 1 to Aug 31), which OCA uses for its annual reports.",
        cols=[
            col("Date", "dateTime", key=True, date=True, fmt="Short Date"),
            col("Year", "int64", fmt="0"), col("Month Number", "int64", hidden=True, fmt="0"),
            col("Month", "dateTime", date=True, fmt="mmm yyyy"),
            col("Month Name", "string", sort_by="Month Number"),
            col("Fiscal Year Number", "int64", hidden=True, fmt="0"),
            col("Fiscal Year", "string", sort_by="Fiscal Year Number"),
            col("FY", "string", sort_by="Fiscal Year Number"),
        ]),
    "Court": dict(
        file="courts.parquet",
        desc="Criminal courts. Courts 1 to 16 are County Criminal Courts at Law (misdemeanors); numbered district courts hear felonies.",
        cols=[
            col("Court Key", "int64", hidden=True, key=True), col("Court", "string", sort_by="Court Sort"),
            col("Court Short", "string", sort_by="Court Sort"),
            col("Court Number", "int64", fmt="0"), col("Division", "string"), col("Court Type", "string"),
            col("Court Sort", "int64", hidden=True),
        ]),
    "Offense Level": dict(
        file="offense_levels.parquet",
        desc="Texas offense levels, from capital felony down to Class C misdemeanor.",
        cols=[
            col("Level Key", "int64", hidden=True, key=True),
            col("Offense Level", "string", sort_by="Level Sort"),
            col("Level Group", "string"), col("Level Sort", "int64", hidden=True),
        ]),
    "Offense": dict(
        file="offenses.parquet",
        desc="Current offense on the case, grouped into categories by keyword rules (see pipeline/02_build_model.py).",
        cols=[
            col("Offense Key", "int64", hidden=True, key=True), col("Offense Code", "string"),
            col("Offense", "string"), col("Offense Category", "string"),
        ]),
    "Disposition": dict(
        file="dispositions.parquet",
        desc="How a case ended, as recorded by the clerk, grouped into outcomes.",
        cols=[
            col("Disposition Key", "int64", hidden=True, key=True), col("Disposition", "string"),
            col("Outcome", "string", sort_by="Outcome Sort"), col("Outcome Sort", "int64", hidden=True),
            col("Went to Trial", "string"),
        ]),
    "Case Status": dict(
        file="statuses.parquet",
        desc="Current case status code from the clerk's data dictionary.",
        cols=[
            col("Status Key", "int64", hidden=True, key=True), col("Status Code", "string"),
            col("Case Status", "string"), col("Status Group", "string"),
        ]),
    "Attorney": dict(
        file="attorneys.parquet",
        desc="How the defense attorney is connected to the case (appointed, public defender, hired).",
        cols=[
            col("Attorney Key", "int64", hidden=True, key=True), col("Attorney Connection", "string"),
            col("Attorney Type", "string", sort_by="Attorney Type Sort"),
            col("Attorney Type Sort", "int64", hidden=True),
        ]),
    "Agency": dict(
        file="agencies.parquet",
        desc="Complainant (usually arresting) agency. The 12 largest keep their names; the rest are grouped.",
        cols=[
            col("Agency Key", "int64", hidden=True, key=True), col("Agency (as recorded)", "string"),
            col("Agency", "string"),
        ]),
    "Filing Type": dict(
        file="filing_types.parquet",
        desc="Instrument type of the filing. New cases are counted separately from motions to revoke probation or adjudicate guilt, as OCA does.",
        cols=[
            col("Filing Type Key", "int64", hidden=True, key=True), col("Instrument Code", "string"),
            col("Instrument", "string"), col("Filing Type", "string", sort_by="Filing Type Sort"),
            col("Filing Type Sort", "int64", hidden=True),
        ]),
    "Later Event": dict(
        file="later_events.parquet",
        desc="What happened after deferred adjudication or probation: the later supervision event on the case, if any.",
        cols=[
            col("Later Event Key", "int64", hidden=True, key=True), col("Later Event", "string"),
            col("Later Event Group", "string", sort_by="Later Event Sort"),
            col("Later Event Sort", "int64", hidden=True),
        ]),
    "Supervision": dict(
        file="supervision.parquet",
        desc=("One row per case number sentenced to deferred adjudication or probation, with how the term ended. "
              "Built across all of a case's filings, because a revocation overwrites the original filing's disposition."),
        cols=[
            col("Sentence Date", "dateTime", hidden=True, date=True),
            col("Sentence", "string", sort_by="Sentence Sort"), col("Sentence Sort", "int64", hidden=True),
            col("Court Key", "int64", hidden=True), col("Level Key", "int64", hidden=True),
            col("Ending", "string", sort_by="Ending Sort"), col("Ending Sort", "int64", hidden=True),
            col("Days to End", "int64", fmt="#,0"),
        ]),
    "Pending Snapshot": dict(
        file="pending_snapshot.parquet",
        desc="New cases still open at each month end, by court, offense level and age. Built from every year downloaded, so older open cases are included.",
        cols=[
            col("Month End", "dateTime", hidden=True, date=True), col("Court Key", "int64", hidden=True),
            col("Level Key", "int64", hidden=True),
            col("Age Bucket", "string", sort_by="Age Bucket Sort"), col("Age Bucket Sort", "int64", hidden=True),
            col("Cases", "int64", hidden=True),
        ]),
    "Data Quality": dict(
        file="dq_issues.parquet",
        desc="Records flagged by each data-quality rule, by filing month and court.",
        cols=[
            col("Rule Key", "int64", hidden=True), col("Filed Month", "dateTime", hidden=True, date=True),
            col("Court Key", "int64", hidden=True), col("Flagged", "int64", hidden=True),
        ]),
    "DQ Rule": dict(
        file="dq_rules.parquet",
        desc="The data-quality rule book: what each rule checks and why it matters.",
        cols=[
            col("Rule Key", "int64", hidden=True, key=True), col("Rule", "string"),
            col("What It Checks", "string"), col("Severity", "string", sort_by="Severity Sort"),
            col("Severity Sort", "int64", hidden=True), col("Why It Matters", "string"),
        ]),
    "Build Info": dict(
        file="meta.parquet",
        desc="When the source extract was produced and how many rows were read.",
        cols=[
            col("Extract Date", "dateTime", date=True, fmt="mmm d, yyyy"),
            col("Rows Read", "int64", fmt="#,0"), col("Exact Duplicates", "int64", fmt="#,0"),
        ]),
}

NEW = "'Filing Type'[Filing Type] = \"New case\""
DISPOSED_CTX = "USERELATIONSHIP ( Cases[Disposed Date], 'Calendar'[Date] )"
# Cases filed before the reporting window stay in the table (their dispositions count),
# but have no Calendar row. This filter drops them whenever the measure uses a date.
IN_WINDOW = "KEEPFILTERS ( NOT ISBLANK ( 'Calendar'[Date] ) )"
SUPERVISION_LAST_FY = 2021  # terms take years to end; only judge terms sentenced by FY2021
PARTIAL_FY = ""  # set in main(): note shown on fiscal-year charts while the latest year is incomplete

MEASURES = {  # table -> [(name, folder, format, description, dax)]
    "Cases": [
        ("New Cases Filed", "Caseload", "#,0",
         "New criminal cases filed in the period (excludes motions to revoke or adjudicate and other proceedings).",
         f"CALCULATE ( COUNTROWS ( Cases ), {NEW}, {IN_WINDOW} )"),
        ("Cases Disposed", "Caseload", "#,0",
         "New cases whose disposition date falls in the period.",
         f"CALCULATE (\n    COUNTROWS ( Cases ),\n    {DISPOSED_CTX},\n    {NEW},\n    NOT ISBLANK ( Cases[Disposed Date] ),\n    {IN_WINDOW}\n)"),
        ("Clearance Rate", "Caseload", "0.0%",
         "Cases disposed divided by new cases filed. Above 100% means the backlog is shrinking.",
         "DIVIDE ( [Cases Disposed], [New Cases Filed] )"),
        ("Clearance Color", "Formatting", None,
         "Bar color for clearance rate: highlights periods when the backlog grew fastest (under 95%).",
         f"IF ( [Clearance Rate] < 0.95, \"{SERIES[1]}\", \"{SERIES[0]}\" )"),
        ("Motions to Revoke Filed", "Caseload", "#,0",
         "Motions to revoke probation or adjudicate guilt filed on existing cases.",
         f"CALCULATE ( COUNTROWS ( Cases ), 'Filing Type'[Filing Type] = \"Motion to revoke or adjudicate\", {IN_WINDOW} )"),
        ("Felony Cases Filed", "Caseload", "#,0", "New cases filed in felony (district) courts.",
         "CALCULATE ( [New Cases Filed], 'Court'[Division] = \"Felony\" )"),
        ("Misdemeanor Cases Filed", "Caseload", "#,0", "New cases filed in misdemeanor (county) courts.",
         "CALCULATE ( [New Cases Filed], 'Court'[Division] = \"Misdemeanor\" )"),
        ("Median Days to Disposition", "Time to disposition", "#,0",
         "Median days from filing to disposition, for new cases disposed in the period.",
         f"CALCULATE (\n    MEDIAN ( Cases[Days to Disposition] ),\n    {DISPOSED_CTX},\n    {NEW},\n    {IN_WINDOW}\n)"),
        ("Average Days to Disposition", "Time to disposition", "#,0",
         "Average days from filing to disposition, for new cases disposed in the period. Pulled up by a few very old cases; compare with the median.",
         f"CALCULATE (\n    AVERAGE ( Cases[Days to Disposition] ),\n    {DISPOSED_CTX},\n    {NEW},\n    {IN_WINDOW}\n)"),
        ("% Disposed Within 180 Days", "Time to disposition", "0%",
         "Share of cases disposed in the period that took 180 days or less.",
         "DIVIDE ( CALCULATE ( [Cases Disposed], Cases[Days to Disposition] <= 180 ), [Cases Disposed] )"),
        ("Dismissal Rate", "Outcomes", "0.0%", "Share of disposed cases that were dismissed.",
         "DIVIDE ( CALCULATE ( [Cases Disposed], 'Disposition'[Outcome] = \"Dismissed\" ), [Cases Disposed] )"),
        ("Conviction Rate", "Outcomes", "0.0%",
         "Share of disposed cases ending in a conviction, including probation (community supervision after a guilty finding).",
         "DIVIDE ( CALCULATE ( [Cases Disposed], 'Disposition'[Outcome] IN { \"Convicted\", \"Probation\" } ), [Cases Disposed] )"),
        ("Deferred Adjudication Rate", "Outcomes", "0.0%",
         "Share of disposed cases given deferred adjudication (supervision without a conviction if completed).",
         "DIVIDE ( CALCULATE ( [Cases Disposed], 'Disposition'[Outcome] = \"Deferred adjudication\" ), [Cases Disposed] )"),
        ("Trial Rate", "Outcomes", "0.0%", "Share of disposed cases decided by a jury or bench trial.",
         "DIVIDE ( CALCULATE ( [Cases Disposed], 'Disposition'[Went to Trial] = \"Yes\" ), [Cases Disposed] )"),
        ("Records Checked", "Data quality", "#,0",
         "Every filing record checked by the data-quality rules, including duplicate copies.",
         f"CALCULATE ( COUNTROWS ( Cases ), {IN_WINDOW} ) + [Duplicates Removed]"),
        ("Records With Issues", "Data quality", "#,0",
         "Records failing at least one data-quality rule (duplicate copies count once each).",
         f"CALCULATE ( COUNTROWS ( Cases ), Cases[DQ Issues] > 0, {IN_WINDOW} ) + [Duplicates Removed]"),
        ("Issue Rate", "Data quality", "0.0%", "Records with issues divided by records checked.",
         "DIVIDE ( [Records With Issues], [Records Checked] )"),
    ],
    "Supervision": [
        ("Supervision Terms", "Outcomes", "#,0",
         f"Deferred adjudication or probation sentences given in the period, through FY{SUPERVISION_LAST_FY} "
         "so most terms have had time to end.",
         f"CALCULATE (\n    COUNTROWS ( Supervision ),\n    KEEPFILTERS ( 'Calendar'[Fiscal Year Number] <= {SUPERVISION_LAST_FY} ),\n"
         f"    {IN_WINDOW}\n)"),
        ("Supervision Completion Rate", "Outcomes", "0.0%",
         "Of supervision terms with a recorded ending, the share completed rather than revoked, adjudicated or ended unsatisfactorily.",
         "DIVIDE (\n    CALCULATE ( [Supervision Terms], Supervision[Ending] = \"Completed\" ),\n"
         "    CALCULATE ( [Supervision Terms], Supervision[Ending] <> \"No end recorded\" )\n)"),
        ("Revocation Rate", "Outcomes", "0.0%",
         "Of supervision terms with a recorded ending, the share revoked or adjudicated guilty.",
         "DIVIDE (\n    CALCULATE ( [Supervision Terms], Supervision[Ending] = \"Revoked or adjudicated\" ),\n"
         "    CALCULATE ( [Supervision Terms], Supervision[Ending] <> \"No end recorded\" )\n)"),
    ],
    "Pending Snapshot": [
        ("Pending Cases", "Backlog", "#,0",
         "New cases open at the end of the period (latest month end in the filter). Includes inactive cases such as outstanding warrants.",
         "VAR LastMonthEnd = MAX ( 'Pending Snapshot'[Month End] )\nRETURN\n    CALCULATE ( SUM ( 'Pending Snapshot'[Cases] ), 'Pending Snapshot'[Month End] = LastMonthEnd )"),
        ("Pending Over 1 Year", "Backlog", "#,0", "Open cases filed more than 365 days before the period end.",
         "CALCULATE ( [Pending Cases], 'Pending Snapshot'[Age Bucket] = \"Over 1 year\" )"),
        ("% Pending Over 1 Year", "Backlog", "0.0%", "Share of open cases older than one year.",
         "DIVIDE ( [Pending Over 1 Year], [Pending Cases] )"),
    ],
    "Data Quality": [
        ("Records Flagged", "Data quality", "#,0", "Records flagged by the rule(s) in context. One record can fail several rules.",
         "SUM ( 'Data Quality'[Flagged] )"),
        ("Duplicates Removed", "Data quality", "#,0", "Duplicate copies removed before counting.",
         "CALCULATE ( [Records Flagged], 'DQ Rule'[Rule Key] = 1 ) + 0"),
    ],
}

RELATIONSHIPS = [  # from (many side), to (one side), active
    ("Cases", "Filed Date", "Calendar", "Date", True),
    ("Cases", "Disposed Date", "Calendar", "Date", False),
    ("Cases", "Court Key", "Court", "Court Key", True),
    ("Cases", "Level Key", "Offense Level", "Level Key", True),
    ("Cases", "Offense Key", "Offense", "Offense Key", True),
    ("Cases", "Disposition Key", "Disposition", "Disposition Key", True),
    ("Cases", "Status Key", "Case Status", "Status Key", True),
    ("Cases", "Attorney Key", "Attorney", "Attorney Key", True),
    ("Cases", "Agency Key", "Agency", "Agency Key", True),
    ("Cases", "Filing Type Key", "Filing Type", "Filing Type Key", True),
    ("Cases", "Later Event Key", "Later Event", "Later Event Key", True),
    ("Supervision", "Sentence Date", "Calendar", "Date", True),
    ("Supervision", "Court Key", "Court", "Court Key", True),
    ("Supervision", "Level Key", "Offense Level", "Level Key", True),
    ("Pending Snapshot", "Month End", "Calendar", "Date", True),
    ("Pending Snapshot", "Court Key", "Court", "Court Key", True),
    ("Pending Snapshot", "Level Key", "Offense Level", "Level Key", True),
    ("Data Quality", "Filed Month", "Calendar", "Date", True),
    ("Data Quality", "Court Key", "Court", "Court Key", True),
    ("Data Quality", "Rule Key", "DQ Rule", "Rule Key", True),
]


def indent(text: str, tabs: int) -> str:
    return "\n".join("\t" * tabs + line if line else line for line in text.splitlines())


def write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def quote_tables(dax: str) -> str:
    """Quote bare table references (e.g. Cases[x], COUNTROWS ( Cases )): the DAX parser rejects some unquoted names."""
    for t in TABLES:
        dax = re.sub(rf"(?<![\w'\[]){re.escape(t)}(?=\[|\s*\))", f"'{t}'", dax)
    return dax


def table_tmdl(name: str, spec: dict) -> str:
    out = [f"/// {spec['desc']}", f"table {q(name)}"]
    if spec.get("date_table"):
        out.append("\tdataCategory: Time")
    out.append("")
    for m_name, folder, fmt, desc, dax in MEASURES.get(name, []):
        dax = quote_tables(dax)
        out.append(f"\t/// {desc}")
        if "\n" in dax:
            out.append(f"\tmeasure {q(m_name)} =")
            out.append(indent(dax, 3))
        else:
            out.append(f"\tmeasure {q(m_name)} = {dax}")
        if fmt:
            out.append(f"\t\tformatString: {fmt}")
        out.append(f"\t\tdisplayFolder: {folder}")
        out.append("")
    for c in spec["cols"]:
        out.append(f"\tcolumn {q(c['name'])}")
        out.append(f"\t\tdataType: {c['dtype']}")
        if c["hidden"]:
            out.append("\t\tisHidden")
        if c["key"]:
            out.append("\t\tisKey")
        if c["fmt"]:
            out.append(f"\t\tformatString: {c['fmt']}")
        out.append("\t\tsummarizeBy: none")
        out.append(f"\t\tsourceColumn: {c['name']}")
        if c["sort_by"]:
            out.append(f"\t\tsortByColumn: {q(c['sort_by'])}")
        if c["date"]:
            out.append("")
            out.append("\t\tannotation UnderlyingDateTimeDataType = Date")
        out.append("")
    m = (f"let\n    Source = Parquet.Document(File.Contents(DataFolder & \"{spec['file']}\"))\nin\n    Source")
    out.append(f"\tpartition {q(name)} = m")
    out.append("\t\tmode: import")
    out.append("\t\tsource =")
    out.append(indent(m, 4))
    out.append("")
    return "\n".join(out) + "\n"


def build_semantic_model():
    d = SM / "definition"
    write(SM / "definition.pbism", json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/semanticModel/definitionProperties/1.0.0/schema.json",
        "version": "4.2", "settings": {"qnaEnabled": False}}, indent=2))
    write(d / "database.tmdl", "database\n\tcompatibilityLevel: 1601\n")
    query_order = json.dumps(["DataFolder", *TABLES.keys()])
    model = ["model Model", "\tculture: en-US", "\tdefaultPowerBIDataSourceVersion: powerBI_V3",
             "\tdiscourageImplicitMeasures", "\tsourceQueryCulture: en-US", "\tdataAccessOptions",
             "\t\tlegacyRedirects", "\t\treturnErrorValuesAsNull", "",
             "annotation __PBI_TimeIntelligenceEnabled = 0", "",
             f"annotation PBI_QueryOrder = {query_order}", ""]
    model += [f"ref table {q(t)}" for t in TABLES] + [""]
    write(d / "model.tmdl", "\n".join(model))
    folder = str(MODEL_DATA) + "\\"
    write(d / "expressions.tmdl",
          "/// Folder holding the parquet files written by pipeline/02_build_model.py. Change this after cloning the repo.\n"
          f"expression DataFolder = \"{folder}\" meta [IsParameterQuery = true, Type = \"Text\", IsParameterQueryRequired = true]\n\n"
          "\tannotation PBI_ResultType = Text\n")
    rel = []
    for i, (ft, fc, tt, tc, active) in enumerate(RELATIONSHIPS, start=1):
        rel.append(f"relationship rel{i:02d}_{ft.replace(' ', '')}_{fc.replace(' ', '')}")
        if not active:
            rel.append("\tisActive: false")
        rel.append(f"\tfromColumn: {q(ft)}.{q(fc)}")
        rel.append(f"\ttoColumn: {q(tt)}.{q(tc)}")
        rel.append("")
    write(d / "relationships.tmdl", "\n".join(rel))
    for name, spec in TABLES.items():
        write(d / "tables" / f"{name}.tmdl", table_tmdl(name, spec))


# ==================================================================================
# Report (PBIR)
# ==================================================================================
VC_SCHEMA = "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/visualContainer/2.1.0/schema.json"
PAGE_SCHEMA = "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/page/1.4.0/schema.json"


def lit(v: str) -> dict:
    return {"expr": {"Literal": {"Value": v}}}


def s(text: str) -> dict:  # string literal
    return lit("'" + text.replace("'", "''") + "'")


def color(hexv: str) -> dict:
    return {"solid": {"color": s(hexv)}}


def C(entity: str, prop: str) -> dict:
    return {"Column": {"Expression": {"SourceRef": {"Entity": entity}}, "Property": prop}}


def M(entity: str, prop: str) -> dict:
    return {"Measure": {"Expression": {"SourceRef": {"Entity": entity}}, "Property": prop}}


def ref(field: dict) -> str:
    kind = "Column" if "Column" in field else "Measure"
    return f"{field[kind]['Expression']['SourceRef']['Entity']}.{field[kind]['Property']}"


def proj(field: dict, label: str | None = None, active: bool | None = None) -> dict:
    kind = "Column" if "Column" in field else "Measure"
    p = {"field": field, "queryRef": ref(field), "nativeQueryRef": label or field[kind]["Property"]}
    if label:
        p["displayName"] = label
    if active is not None:
        p["active"] = active
    return p


def series_fill(entity: str, prop: str, value: str, hexv: str) -> dict:
    return {"properties": {"fill": color(hexv)},
            "selector": {"data": [{"scopeId": {"Comparison": {
                "ComparisonKind": 0, "Left": C(entity, prop),
                "Right": {"Literal": {"Value": "'" + value + "'"}}}}}]}}


def measure_rule_fill(color_measure: dict) -> dict:
    """Color every data point from a measure that returns a hex color."""
    return {"properties": {"fill": {"solid": {"color": {"expr": color_measure}}}},
            "selector": {"data": [{"dataViewWildcard": {"matchingOption": 1}}]}}


def measure_fill(field: dict, hexv: str) -> dict:
    return {"properties": {"fill": color(hexv)}, "selector": {"metadata": ref(field)}}


def exclude(entity: str, prop: str, values: list[str]) -> dict:
    """Visual-level filter: hide the listed category values."""
    alias = "x"
    return {"filters": [{
        "name": "excl" + re.sub(r"\W", "", entity + prop),
        "field": C(entity, prop), "type": "Categorical",
        "filter": {"Version": 2, "From": [{"Name": alias, "Entity": entity, "Type": 0}],
                   "Where": [{"Condition": {"Not": {"Expression": {"In": {
                       "Expressions": [{"Column": {"Expression": {"SourceRef": {"Source": alias}}, "Property": prop}}],
                       "Values": [[{"Literal": {"Value": "'" + v + "'"}}] for v in values]}}}}}]},
        "objects": {"general": [{"properties": {"isInvertedSelectionMode": lit("true")}}]}}]}


# The seven levels criminal courts hear. Records missing a degree (0.2%) are covered on the
# Data quality page; Class C misdemeanors (fine-only) belong in justice and municipal courts.
MAIN_LEVELS = exclude("Offense Level", "Offense Level",
                      ["Not recorded", "Felony, degree missing", "Misdemeanor, degree missing",
                       "Class C misdemeanor"])


def table_objects(widths: list, totals=True):
    """widths: [(field, px)]. Wraps long text and fixes column widths."""
    o = {"values": [{"properties": {"wordWrap": lit("true")}}],
         "columnHeaders": [{"properties": {"wordWrap": lit("true")}}],
         "columnWidth": [{"properties": {"value": lit(f"{px}D")}, "selector": {"metadata": ref(f)}}
                         for f, px in widths]}
    if not totals:
        o["total"] = [{"properties": {"totals": lit("false")}}]
    return o
NO_COURT = exclude("Court", "Court Short", ["Unknown court"])


class Page:
    def __init__(self, key: str, title: str, subtitle: str):
        self.key, self.title, self.subtitle = key, title, subtitle
        self.visuals: list[dict] = []

    def add(self, name, vtype, x, y, w, h, *, query=None, objects=None, title=None, subtitle=None,
            container=None, sort=None, sync=None, filters=None, fixed=False):
        """Positions are on the 1280-wide content grid; the sidebar style shifts them right
        by the rail width unless fixed=True (the rail itself)."""
        if not fixed:
            x += S["rail"]
        vis = {"visualType": vtype}
        if query is not None:
            vis["query"] = {"queryState": query}
            if sort:
                field, direction = sort
                vis["query"]["sortDefinition"] = {"sort": [{"field": field, "direction": direction}],
                                                  "isDefaultSort": False}
        if objects:
            vis["objects"] = objects
        vco = dict(container or {})
        if title and S.get("upper"):
            title = title.upper()
        if title is not None:
            vco["title"] = [{"properties": {"show": lit("true"), "text": s(title)}}]
        if subtitle:
            vco["subTitle"] = [{"properties": {"show": lit("true"), "text": s(subtitle)}}]
        if vco:
            vis["visualContainerObjects"] = vco
        if sync:
            vis["syncGroup"] = {"groupName": sync, "fieldChanges": True, "filterChanges": True}
        vis["drillFilterOtherVisuals"] = True
        n = len(self.visuals)
        container_json = {
            "$schema": VC_SCHEMA, "name": name,
            "position": {"x": x, "y": y, "z": (n + 1) * 1000, "height": h, "width": w, "tabOrder": (n + 1) * 1000},
            "visual": vis}
        if filters:
            container_json["filterConfig"] = filters
        self.visuals.append(container_json)


def textbox_paragraphs(paragraphs):
    """paragraphs: list of (text, size_pt, color, bold) or list of runs."""
    out = []
    for p in paragraphs:
        runs = p if isinstance(p, list) else [p]
        out.append({"textRuns": [{
            "value": text,
            "textStyle": {"fontFamily": "Segoe UI Semibold" if bold else "Segoe UI",
                          "fontSize": f"{size}pt", "color": col_}} for text, size, col_, bold in runs]})
    return {"general": [{"properties": {"paragraphs": out}}]}


NO_CHROME = {"background": [{"properties": {"show": lit("false")}}],
             "border": [{"properties": {"show": lit("false")}}],
             "title": [{"properties": {"show": lit("false")}}],
             "visualHeader": [{"properties": {"show": lit("false")}}],
             "dropShadow": [{"properties": {"show": lit("false")}}],
             "padding": [{"properties": {"top": lit("0D"), "bottom": lit("0D"), "left": lit("0D"), "right": lit("0D")}}]}


def shape(page: Page, name, x, y, w, h, fill, *, fixed=False, radius=0):
    """A plain filled rectangle (header band, side rail)."""
    page.add(name, "shape", x, y, w, h, fixed=fixed, container=NO_CHROME, objects={
        "shape": [{"properties": {"tileShape": s("rectangleRounded" if radius else "rectangle")}}],
        "fill": [{"properties": {"show": lit("true"), "fillColor": color(fill), "transparency": lit("0D")},
                  "selector": {"id": "default"}}],
        "outline": [{"properties": {"show": lit("false")}, "selector": {"id": "default"}}]})


PAGE_NAMES = {"overview": "Overview", "backlog": "Backlog", "caseMix": "Case mix", "courts": "Courts",
              "outcomes": "Outcomes", "dataQuality": "Data quality", "about": "About"}


def nav_button(page: Page, target: str, x, y, w, h, *, pill=False):
    """A page link. pill=True: a centered, fully rounded pill (header navigation)."""
    current = target == page.key
    outline_color, outline = HAIRLINE, current
    if "nav" in S:  # themed: the style names its on / off / hover fills
        nv = S["nav"]
        fill, fill_t, ink = nv["on"] if current else nv["off"]
        hover, hover_t = nv["hover"] if not current else nv["on"][:2]
        outline = bool(nv["outline"]) and not current
        outline_color = nv["outline"] or HAIRLINE
    elif "rail_ink" in S:  # translucent white pill on the navy rail
        ink = S["rail_ink"] if current else S["rail_ink_2"]
        fill, fill_t, hover, hover_t, outline = "#FFFFFF", "86D" if current else "100D", "#FFFFFF", "90D", False
    else:
        ink = INK if current else INK_2
        fill, fill_t = (SURFACE if current else S["rail_bg"]), "0D"
        hover, hover_t = (SURFACE if current else "#EAE9E5"), "0D"
    text = {"text": s(PAGE_NAMES[target]), "fontColor": color(ink), "fontSize": lit("9D" if pill else "10D"),
            "fontFamily": s("Segoe UI Semibold" if current else "Segoe UI"),
            "horizontalAlignment": s("center" if pill else "left"), "leftMargin": lit("0D" if pill else "12D")}
    page.add(f"nav_{target}", "actionButton", x, y, w, h, fixed=True, objects={
        "icon": [{"properties": {"show": lit("false")}}],
        "text": [{"properties": {"show": lit("true")}}, {"properties": text, "selector": {"id": "default"}}],
        "fill": [{"properties": {"show": lit("true")}},
                 {"properties": {"fillColor": color(fill), "transparency": lit(fill_t)}, "selector": {"id": "default"}},
                 {"properties": {"fillColor": color(hover), "transparency": lit(hover_t)}, "selector": {"id": "hover"}}],
        "outline": [{"properties": {"show": lit("true" if outline else "false")}},
                    {"properties": {"lineColor": color(outline_color), "weight": lit("1D")},
                     "selector": {"id": "default"}}],
        "shape": [{"properties": {"tileShape": s("rectangleRounded"),
                                  "roundEdge": lit(f"{h // 2 if pill else 6}L")},
                   "selector": {"id": "default"}}]},
        container={**NO_CHROME, "visualLink": [{"properties": {
            "show": lit("true"), "type": s("PageNavigation"), "navigationSection": s(target)}}]})


def slicer(page: Page, name, field, label, x, y, w, h, *, fixed=False, on_dark=False, header_color=None,
           show_header=True):
    transparent = on_dark or "bg" in S
    pad = ("6D", "10D") if show_header else ("2D", "2D")
    page.add(name, "slicer", x, y, w, h, fixed=fixed,
             query={"Values": {"projections": [proj(field, label, active=True)]}},
             objects={"data": [{"properties": {"mode": s("Dropdown")}}],
                      "header": [{"properties": {"show": lit("true" if show_header else "false"),
                                                 "fontColor": color(header_color or (S.get("band_ink_2", INK_2)
                                                                                     if on_dark else INK_2)),
                                                 "textSize": lit("9D")}}],
                      "items": [{"properties": {"fontColor": color(INK), "textSize": lit("10D"),
                                                "background": color(SURFACE)}}]},
             container={"title": [{"properties": {"show": lit("false")}}],
                        "background": [{"properties": {"show": lit("false" if transparent else "true"),
                                                       "color": color(SURFACE)}}],
                        "border": [{"properties": {"show": lit("true" if S["border"] else "false"),
                                                   "color": color(HAIRLINE), "radius": lit("8D")}}],
                        "dropShadow": [{"properties": {"show": lit("false")}}],
                        "padding": [{"properties": {"top": lit(pad[0]), "bottom": lit(pad[0]),
                                                    "left": lit(pad[1]), "right": lit(pad[1])}}]},
             sync=name)


def nav_pills(page: Page, y=14, h=28, right=1256, gap=6):
    """Header page navigation: one pill per page, right-aligned, sized to its label."""
    widths = [round(30 + 6.4 * len(name)) for name in PAGE_NAMES.values()]
    x = right - sum(widths) - gap * (len(widths) - 1)
    page.track = (x - 5, y - 4, right + 5, y + h + 4)  # the drawn track behind the pills
    for key, w in zip(PAGE_NAMES, widths):
        nav_button(page, key, x, y, w, h, pill=True)
        x += w + gap


SLICERS = [("slicerFiscalYear", C("Calendar", "Fiscal Year"), "Fiscal year"),
           ("slicerDivision", C("Court", "Division"), "Division")]


def header(page: Page, data_as_of: str, slicers=True, band_h=136):
    mode = S["header"]
    ink, ink_2 = INK, INK_2
    drawn = "bg" in S  # band and rail are drawn in the background image, not as shapes
    # The background renderer needs the band height: the style's own on pages with headline
    # tiles, the short 84 px band on pages without them (Courts, About).
    page.band_h = S.get("band_h", band_h) if band_h > 100 else band_h
    if mode == "band":
        if not drawn:
            shape(page, "headerBand", 0, 0, 1280, band_h, S["band"])
        ink, ink_2 = S["band_ink"], S["band_ink_2"]
    if mode == "rail":
        rail = S["rail"]
        r_ink, r_ink_2 = S.get("rail_ink", INK), S.get("rail_ink_2", INK_2)
        inset = 12 if S.get("bg", {}).get("rail_panel") else 0  # rail drawn as an inset rounded panel
        if not drawn:
            shape(page, "rail", 0, 0, rail, 720, S["rail_bg"], fixed=True)
        page.add("wordmark", "textbox", 16 + inset, 18 + inset, rail - 32 - 2 * inset, 56, fixed=True,
                 container=NO_CHROME,
                 objects=textbox_paragraphs([("Docket", 15, r_ink, True),
                                             ("Harris County criminal courts", 9, r_ink_2, False)]))
        for i, key in enumerate(PAGE_NAMES):
            nav_button(page, key, 12 + inset, 92 + inset + i * 40, rail - 24 - 2 * inset, 34)
        if slicers:
            for i, (name, field, label) in enumerate(SLICERS):
                slicer(page, name, field, label, 12 + inset, 392 + inset + i * 70, rail - 24 - 2 * inset, 62,
                       fixed=True, header_color=r_ink_2)
        page.add("railFooter", "textbox", 16 + inset, 640 - inset, rail - 32 - 2 * inset, 64, fixed=True,
                 container=NO_CHROME,
                 objects=textbox_paragraphs([(data_as_of, 9, r_ink_2, False),
                                             ("Source: Harris County District Clerk", 9, r_ink_2, False)]))
    title_pt = 20 if STYLE == "editorial" else 16 if mode == "pills" else 18
    tx = S.get("title_x", 20)
    page.add("pageTitle", "textbox", tx, 8, 800 - tx if mode != "pills" else 655 - tx, 46,
             objects=textbox_paragraphs([(page.title, title_pt, ink, True)]), container=NO_CHROME)
    subtitle = page.subtitle if mode == "rail" else f"{page.subtitle}  ·  {data_as_of}"
    page.add("pageSubtitle", "textbox", tx, 44 if mode == "pills" else 48, 840 - tx, 32,
             objects=textbox_paragraphs([(subtitle, 10, ink_2, False)]), container=NO_CHROME)
    if mode == "pills":  # pills top right; compact filters, labels beside them, on the second row
        nav_pills(page)
        if slicers:
            x = 878
            for (name, field, label), lw, sw in zip(SLICERS, (68, 56), (118, 124)):
                page.add(f"{name}Label", "textbox", x, 57, lw, 22, container=NO_CHROME,
                         objects=textbox_paragraphs([(label, 9, ink_2, False)]))
                slicer(page, name, field, label, x + lw, 46, sw, 34, show_header=False)
                x += lw + sw + 6
        return
    if slicers and mode != "rail":
        for i, (name, field, label) in enumerate(SLICERS):
            slicer(page, name, field, label, 852 + i * 206, 14, 196, 60, on_dark=(mode == "band"))


def card_objects(n, *, value_color=None, label_color=None, divider_color=None, value_pt=24, divider=True):
    value_color, label_color = value_color or INK, label_color or INK_2
    divider_color = divider_color or HAIRLINE
    fill = ({"fillColor": color(SURFACE), "transparency": lit("100D")} if "bg" in S
            else {"show": lit("false")})
    return {
        "layout": [{"properties": {"orientation": lit("0D"), "columnCount": lit(f"{n}L"),
                                   "alignment": s("left"), "style": s("Cards")}}],
        "value": [{"properties": {"fontColor": color(value_color), "fontSize": lit(f"{value_pt}D"),
                                  "fontFamily": s("Segoe UI Semibold"), "labelDisplayUnits": lit("1D")},
                   "selector": {"id": "default"}}],
        "label": [{"properties": {"fontColor": color(label_color), "fontSize": lit("10D")},
                   "selector": {"id": "default"}}],
        "padding": [{"properties": {"paddingSelection": s("Narrow")}, "selector": {"id": "default"}}],
        "shadowCustom": [{"properties": {"show": lit("false")}, "selector": {"id": "default"}}],
        "accentBar": [{"properties": {"show": lit("false")}, "selector": {"id": "default"}}],
        "outline": [{"properties": {"show": lit("false")}, "selector": {"id": "default"}}],
        "fillCustom": [{"properties": fill, "selector": {"id": "default"}}],
        "divider": [{"properties": {"show": lit("true" if divider else "false"), "color": color(divider_color)},
                     "selector": {"id": "default"}}],
    }


NO_SPARK = {"Duplicates Removed", "Supervision Completion Rate"}  # no meaningful monthly trend


def kpis(page: Page, items, y=88, h=96):
    """items: list of (measure field, label). Layout follows the style's kpi mode."""
    mode = S["kpi"]
    bare = {"title": [{"properties": {"show": lit("false")}}],
            "visualHeader": [{"properties": {"show": lit("false")}}]}
    if mode == "tiles":  # one bordered tile per number
        gap = 16
        w = (1232 - gap * (len(items) - 1)) / len(items)
        for i, (f, label) in enumerate(items):
            x = round(24 + i * (w + gap))
            if S.get("spark") and f["Measure"]["Property"] not in NO_SPARK:
                # The number's monthly trend for the filtered period, drawn faintly behind it.
                page.add(f"spark{i + 1}", "areaChart", x + 10, y + round(h * 0.44), round(w) - 20, round(h * 0.56) - 6,
                         query={"Category": {"projections": [proj(C("Calendar", "Month"), "Month", active=True)]},
                                "Y": {"projections": [proj(f, label)]}},
                         objects={"general": [{"properties": {"responsive": lit("false")}}],  # no icon when small
                                  "legend": [{"properties": {"show": lit("false")}}],
                                  "categoryAxis": [{"properties": {"show": lit("false")}}],
                                  "valueAxis": [{"properties": {"show": lit("false"), "gridlineShow": lit("false")}}],
                                  "lineStyles": [{"properties": {"strokeWidth": lit("1D"), "showMarker": lit("false")}}],
                                  "dataPoint": [measure_fill(f, S["pal"]["spark"])]},
                         container={**NO_CHROME})
            page.add(f"kpi{i + 1}", "cardVisual", x, y, round(w), h,
                     query={"Data": {"projections": [proj(f, label)]}},
                     objects=card_objects(1, divider=False), container=bare)
        return
    if mode == "band":  # white tiles straddle the bottom edge of the navy band
        objects = card_objects(len(items), divider=False)
        container = {**bare, "background": [{"properties": {"show": lit("false")}}],
                     "border": [{"properties": {"show": lit("false")}}]}
    elif mode == "plain":
        objects = card_objects(len(items), value_pt=28)
        container = {**bare, "background": [{"properties": {"show": lit("false")}}],
                     "border": [{"properties": {"show": lit("false")}}],
                     "divider": [{"properties": {"show": lit("false")}}]}
    else:
        objects, container = card_objects(len(items)), bare
    page.add("kpiRow", "cardVisual", 24, y, 1232, h,
             query={"Data": {"projections": [proj(f, label) for f, label in items]}},
             objects=objects, container=container)


def chart_objects(*, labels=False, legend=True, line=False, fills=None, thousands=False,
                  exact=False, precision=None, label_width=None, value_axis=True):
    """labels: data labels; thousands: show K on axis (and labels unless exact); exact: labels
    without display units; precision: decimals on labels; label_width: % of the visual the
    category-axis labels may take (bar charts with long names); value_axis: show the value axis."""
    o = {"legend": [{"properties": {"show": lit("true" if legend else "false"), "position": s("Top"),
                                    "showTitle": lit("false")}}]}
    if labels:
        props = {"show": lit("true"), "color": color(INK), "fontSize": lit("9D")}
        if exact:
            props["labelDisplayUnits"] = lit("1D")
        elif thousands:
            props["labelDisplayUnits"] = lit("1000D")
            props["labelPrecision"] = lit("0L")
        if precision is not None:
            props["labelPrecision"] = lit(f"{precision}L")
        o["labels"] = [{"properties": props}]
    va = {}
    if thousands:
        va["labelDisplayUnits"] = lit("1000D")
    if not value_axis:
        va["show"] = lit("false")
    if va:
        o["valueAxis"] = [{"properties": va}]
    if label_width:
        o["categoryAxis"] = [{"properties": {"maxMarginFactor": lit(f"{label_width}L")}}]
    if line:
        o["lineStyles"] = [{"properties": {"strokeWidth": lit("2D"), "showMarker": lit("false")}}]
    if fills:
        o["dataPoint"] = fills
    return o


def build_pages(as_of: str):
    pages = []
    cal_month, fy = C("Calendar", "Month"), C("Calendar", "FY")
    filed, disposed = M("Cases", "New Cases Filed"), M("Cases", "Cases Disposed")
    clearance, median = M("Cases", "Clearance Rate"), M("Cases", "Median Days to Disposition")
    pending, pend1y = M("Pending Snapshot", "Pending Cases"), M("Pending Snapshot", "Pending Over 1 Year")
    pend1y_pct = M("Pending Snapshot", "% Pending Over 1 Year")
    division = C("Court", "Division")
    court = C("Court", "Court Short")
    level = C("Offense Level", "Offense Level")
    outcome = C("Disposition", "Outcome")
    division_fills = [series_fill("Court", "Division", k, v) for k, v in DIVISION_COLORS.items()]
    outcome_fills = [series_fill("Disposition", "Outcome", k, v) for k, v in OUTCOME_COLORS.items()]
    by_fy = lambda: {"Category": {"projections": [proj(fy, "Fiscal year", active=True)]}}  # noqa: E731

    # Grid: 24 px margins, 16 px gutters, two 608 px columns. Rows: KPI 92, then 2 x 250.
    L, R, W2 = 24, 648, 608
    ROW1, ROW2, H = 196, 456, 246

    # 1. Overview ------------------------------------------------------------------
    p = Page("overview", "Harris County criminal courts: caseload overview",
             "New criminal cases in county (misdemeanor) and district (felony) courts")
    header(p, as_of)
    kpis(p, [(filed, "New cases filed"), (disposed, "Cases disposed"), (clearance, "Clearance rate"),
             (pending, "Pending at period end"), (median, "Median days to disposition")])
    p.add("filedVsDisposed", "lineChart", L, ROW1, W2, H,
          query={"Category": {"projections": [proj(cal_month, "Month", active=True)]},
                 "Y": {"projections": [proj(filed, "Filed"), proj(disposed, "Disposed")]}},
          objects=chart_objects(line=True, fills=[measure_fill(filed, CONTEXT_GRAY if S["accent"] else SERIES[0]),
                                                  measure_fill(disposed, SERIES[0] if S["accent"] else SERIES[1])]),
          title="New cases filed and disposed, by month",
          subtitle="When disposed falls below filed, cases pile up.")
    p.add("clearanceByFy", "clusteredColumnChart", R, ROW1, W2, H,
          query={**by_fy(), "Y": {"projections": [proj(clearance, "Clearance rate")]}},
          objects=chart_objects(legend=False, fills=[measure_rule_fill(M("Cases", "Clearance Color"))]),
          title="Clearance rate by fiscal year",
          subtitle=f"Disposed ÷ filed. {S.get('pal', {}).get('bad_name', 'Orange')}: under 95%, when the backlog grew fastest. {PARTIAL_FY}",
          sort=(fy, "Ascending"))
    p.add("pendingTrend", "areaChart", L, ROW2, W2, H,
          query={"Category": {"projections": [proj(cal_month, "Month", active=True)]},
                 "Y": {"projections": [proj(pending, "Pending cases")]}},
          objects=chart_objects(line=True, legend=False, thousands=True, fills=[measure_fill(pending, SERIES[0])]),
          title="Pending caseload at month end",
          subtitle="Hurricane Harvey flooded the courthouse in Aug 2017; COVID closed courts in 2020.")
    p.add("filedByLevel", "clusteredBarChart", R, ROW2, W2, H,
          query={"Category": {"projections": [proj(level, "Offense level", active=True)]},
                 "Y": {"projections": [proj(filed, "New cases")]}},
          objects=chart_objects(legend=False, labels=True, thousands=True, label_width=35, value_axis=False,
                                fills=[measure_fill(filed, SERIES[0])]),
          title="New cases by offense level",
          sort=(level, "Ascending"), filters=MAIN_LEVELS)
    pages.append(p)

    # 2. Backlog -------------------------------------------------------------------
    p = Page("backlog", "Backlog and time to disposition",
             "How many cases are open, how old they are, and how long cases take to close")
    header(p, as_of)
    kpis(p, [(pending, "Pending at period end"), (pend1y, "Pending over 1 year"),
             (pend1y_pct, "% pending over 1 year"), (median, "Median days to disposition"),
             (M("Cases", "% Disposed Within 180 Days"), "Disposed within 180 days")])
    age = C("Pending Snapshot", "Age Bucket")
    p.add("pendingByAge", "stackedAreaChart", L, ROW1, W2, H,
          query={"Category": {"projections": [proj(cal_month, "Month", active=True)]},
                 "Series": {"projections": [proj(age, "Case age")]},
                 "Y": {"projections": [proj(pending, "Pending cases")]}},
          objects=chart_objects(thousands=True, fills=[series_fill("Pending Snapshot", "Age Bucket", b, c)
                                                       for b, c in zip(AGE_BUCKETS, AGE_RAMP)]),
          title="Pending caseload by case age", subtitle="Darker is older. The top band is the long-term backlog.")
    p.add("medianByFy", "clusteredColumnChart", R, ROW1, W2, H,
          query={**by_fy(), "Series": {"projections": [proj(division, "Division")]},
                 "Y": {"projections": [proj(median, "Median days")]}},
          objects=chart_objects(fills=division_fills),
          title="Median days to disposition, by fiscal year", subtitle=f"Cases disposed in each year. {PARTIAL_FY}",
          sort=(fy, "Ascending"), filters=exclude("Court", "Division", ["Unknown"]))
    p.add("medianByLevel", "clusteredBarChart", L, ROW2, W2, H,
          query={"Category": {"projections": [proj(level, "Offense level", active=True)]},
                 "Y": {"projections": [proj(median, "Median days")]}},
          objects=chart_objects(legend=False, labels=True, label_width=35, fills=[measure_fill(median, SERIES[0])]),
          title="Median days to disposition, by offense level", sort=(level, "Ascending"), filters=MAIN_LEVELS)
    p.add("oldBacklogByCourt", "clusteredBarChart", R, ROW2, W2, H,
          query={"Category": {"projections": [proj(court, "Court", active=True)]},
                 "Y": {"projections": [proj(pend1y_pct, "% over 1 year")]}},
          objects=chart_objects(legend=False, labels=True, label_width=30, fills=[measure_fill(pend1y_pct, SERIES[0])]),
          title="Share of pending cases older than 1 year, by court",
          subtitle="Old misdemeanor cases are mostly outstanding warrants.",
          sort=(pend1y_pct, "Descending"), filters=NO_COURT)
    pages.append(p)

    # 3. Case mix --------------------------------------------------------------------
    p = Page("caseMix", "What is being filed", "Offense types, levels and arresting agencies for new cases")
    header(p, as_of)
    kpis(p, [(filed, "New cases filed"), (M("Cases", "Felony Cases Filed"), "Felony"),
             (M("Cases", "Misdemeanor Cases Filed"), "Misdemeanor"),
             (M("Cases", "Motions to Revoke Filed"), "Motions to revoke or adjudicate")])
    cat = C("Offense", "Offense Category")
    p.add("byCategory", "clusteredBarChart", L, ROW1, 400, H * 2 + 14,
          query={"Category": {"projections": [proj(cat, "Offense category", active=True)]},
                 "Y": {"projections": [proj(filed, "New cases")]}},
          objects=chart_objects(legend=False, labels=True, thousands=True, label_width=45,
                                fills=[measure_fill(filed, SERIES[0])]),
          title="New cases by offense category", sort=(filed, "Descending"),
          filters=exclude("Offense", "Offense Category", ["Not recorded", "Fugitive and out-of-county"]))
    p.add("filedByFy", "clusteredColumnChart", 440, ROW1, 816, H,
          query={**by_fy(), "Series": {"projections": [proj(division, "Division")]},
                 "Y": {"projections": [proj(filed, "New cases")]}},
          objects=chart_objects(thousands=True, fills=division_fills),
          title="New cases by fiscal year", subtitle=PARTIAL_FY, sort=(fy, "Ascending"),
          filters=exclude("Court", "Division", ["Unknown"]))
    offense = C("Offense", "Offense")
    dismissal = M("Cases", "Dismissal Rate")
    p.add("topOffenses", "tableEx", 440, ROW2, 520, H,
          query={"Values": {"projections": [
              proj(offense, "Offense (as recorded)"), proj(cat, "Category"), proj(filed, "New cases"),
              proj(median, "Median days"), proj(dismissal, "Dismissed")]}},
          objects=table_objects([(offense, 154), (cat, 112), (filed, 64), (median, 56), (dismissal, 72)]),
          title="Most common offenses", sort=(filed, "Descending"))
    p.add("byAgency", "clusteredBarChart", 976, ROW2, 280, H,
          query={"Category": {"projections": [proj(C("Agency", "Agency"), "Agency", active=True)]},
                 "Y": {"projections": [proj(filed, "New cases")]}},
          objects=chart_objects(legend=False, labels=True, thousands=True, label_width=50, value_axis=False,
                                fills=[measure_fill(filed, SERIES[0])]),
          title="New cases by agency", sort=(filed, "Descending"))
    pages.append(p)

    # 4. Courts ----------------------------------------------------------------------
    p = Page("courts", "Court scorecard", "Each criminal court side by side. Filter by division to compare like with like")
    header(p, as_of, band_h=84)
    p.add("scorecard", "tableEx", L, 96, 808, 606,
          query={"Values": {"projections": [
              proj(court, "Court"), proj(division, "Division"), proj(filed, "Filed"), proj(disposed, "Disposed"),
              proj(clearance, "Clearance"), proj(pending, "Pending"), proj(pend1y_pct, "% over 1 yr"),
              proj(median, "Median days")]}},
          objects=table_objects([(court, 120), (division, 110), (filed, 86), (disposed, 86), (clearance, 86),
                                 (pending, 86), (pend1y_pct, 86), (median, 86)]),
          title="Court scorecard", subtitle="Pending counts are at the end of the selected period.",
          sort=(court, "Ascending"), filters=NO_COURT)
    p.add("clearanceByCourt", "clusteredBarChart", 848, 96, 408, 295,
          query={"Category": {"projections": [proj(court, "Court", active=True)]},
                 "Y": {"projections": [proj(clearance, "Clearance rate")]}},
          objects=chart_objects(legend=False, labels=True, label_width=30, fills=[measure_fill(clearance, SERIES[0])]),
          title="Clearance rate by court, lowest first",
          subtitle="Courts 486th to 497th first heard cases in 2023 and 2024.",
          sort=(clearance, "Ascending"), filters=NO_COURT)
    p.add("pendingByCourt", "clusteredBarChart", 848, 407, 408, 295,
          query={"Category": {"projections": [proj(court, "Court", active=True)]},
                 "Y": {"projections": [proj(pending, "Pending cases")]}},
          objects=chart_objects(legend=False, labels=True, thousands=True, exact=True, label_width=30,
                                fills=[measure_fill(pending, SERIES[0])]),
          title="Pending cases by court, most first", sort=(pending, "Descending"), filters=NO_COURT)
    pages.append(p)

    # 5. Outcomes --------------------------------------------------------------------
    p = Page("outcomes", "How cases end", "Outcomes of new cases disposed in the period")
    header(p, as_of)
    kpis(p, [(disposed, "Cases disposed"), (M("Cases", "Dismissal Rate"), "Dismissed"),
             (M("Cases", "Conviction Rate"), "Convicted (incl. probation)"),
             (M("Cases", "Deferred Adjudication Rate"), "Deferred adjudication"),
             (M("Supervision", "Supervision Completion Rate"), "Supervision completed")])
    p.add("outcomeByAttorney", "hundredPercentStackedBarChart", L, ROW1, W2, H,
          query={"Category": {"projections": [proj(C("Attorney", "Attorney Type"), "Attorney type", active=True)]},
                 "Series": {"projections": [proj(outcome, "Outcome")]},
                 "Y": {"projections": [proj(disposed, "Cases disposed")]}},
          objects=chart_objects(labels=True, precision=0, label_width=30, fills=outcome_fills),
          title="Outcome by defense attorney type",
          subtitle="Descriptive only: who gets which lawyer depends on custody and charge.",
          sort=(C("Attorney", "Attorney Type"), "Ascending"), filters=exclude("Attorney", "Attorney Type", ["Other"]))
    p.add("outcomeByFy", "hundredPercentStackedColumnChart", R, ROW1, W2, H,
          query={**by_fy(), "Series": {"projections": [proj(outcome, "Outcome")]},
                 "Y": {"projections": [proj(disposed, "Cases disposed")]}},
          objects=chart_objects(fills=outcome_fills), title="Outcome mix by fiscal year",
          subtitle="Dismissals rose from 27% of outcomes in FY2011 to about two thirds since FY2020.",
          sort=(fy, "Ascending"))
    p.add("outcomeByLevel", "hundredPercentStackedBarChart", L, ROW2, W2, H,
          query={"Category": {"projections": [proj(level, "Offense level", active=True)]},
                 "Series": {"projections": [proj(outcome, "Outcome")]},
                 "Y": {"projections": [proj(disposed, "Cases disposed")]}},
          objects=chart_objects(fills=outcome_fills, label_width=30, value_axis=False), title="Outcome by offense level",
          sort=(level, "Ascending"), filters=MAIN_LEVELS)
    sentence, ending = C("Supervision", "Sentence"), C("Supervision", "Ending")
    p.add("supervisionOutcome", "hundredPercentStackedBarChart", R, ROW2, W2, H,
          query={"Category": {"projections": [proj(sentence, "Sentence", active=True)]},
                 "Series": {"projections": [proj(ending, "How the term ended")]},
                 "Y": {"projections": [proj(M("Supervision", "Supervision Terms"), "Terms")]}},
          objects=chart_objects(labels=True, precision=0, label_width=30,
                                fills=[series_fill("Supervision", "Ending", k, v) for k, v in ENDING_COLORS.items()]),
          title="How supervision terms ended",
          subtitle=f"Sentenced FY2011 to FY{SUPERVISION_LAST_FY}, so most terms have ended. Counted across all of a case's filings.",
          sort=(sentence, "Ascending"))
    pages.append(p)

    # 6. Data quality ----------------------------------------------------------------
    p = Page("dataQuality", "Data quality checks", "Automated checks run on every record before it is counted")
    header(p, as_of)
    flagged = M("Data Quality", "Records Flagged")
    kpis(p, [(M("Cases", "Records Checked"), "Records checked"), (M("Cases", "Records With Issues"), "Records with issues"),
             (M("Cases", "Issue Rate"), "Issue rate"), (M("Data Quality", "Duplicates Removed"), "Exact duplicates removed")])
    p.add("flaggedByRule", "clusteredBarChart", L, ROW1, W2, H,
          query={"Category": {"projections": [proj(C("DQ Rule", "Rule"), "Rule", active=True)]},
                 "Y": {"projections": [proj(flagged, "Records flagged")]}},
          objects=chart_objects(legend=False, labels=True, thousands=True, exact=True, label_width=40,
                                fills=[measure_fill(flagged, SERIES[0])]),
          title="Records flagged, by rule", subtitle="One record can fail several rules.", sort=(flagged, "Descending"))
    p.add("issueRateByFy", "clusteredColumnChart", R, ROW1, W2, H,
          query={**by_fy(), "Y": {"projections": [proj(M("Cases", "Issue Rate"), "Issue rate")]}},
          objects=chart_objects(legend=False, fills=[measure_fill(M("Cases", "Issue Rate"), SERIES[0])]),
          title="Issue rate by fiscal year filed",
          subtitle="Recent filings are lower partly because some checks need a disposition.",
          sort=(fy, "Ascending"))
    rule, sev = C("DQ Rule", "Rule"), C("DQ Rule", "Severity")
    what, why = C("DQ Rule", "What It Checks"), C("DQ Rule", "Why It Matters")
    p.add("ruleBook", "tableEx", L, ROW2, 1232, H,
          query={"Values": {"projections": [
              proj(rule, "Rule"), proj(sev, "Severity"), proj(what, "What it checks"),
              proj(why, "Why it matters"), proj(flagged, "Flagged")]}},
          objects=table_objects([(rule, 196), (sev, 62), (what, 410), (why, 420), (flagged, 70)], totals=False),
          title="Rule book", sort=(flagged, "Descending"))
    pages.append(p)

    # 7. About -----------------------------------------------------------------------
    p = Page("about", "About this report", "Sources, definitions and limits")
    header(p, as_of, slicers=False, band_h=84)
    H_ = lambda t: (t, 12, INK, True)  # noqa: E731
    B = lambda t: (t, 10, INK_2, False)  # noqa: E731
    left = [
        H_("What this shows"),
        B("Criminal caseload for Harris County's 16 County Criminal Courts at Law (misdemeanors) and its "
          "criminal district courts (felonies), measured the way the Texas Office of Court Administration measures "
          "court performance: filings, dispositions, clearance rate, age of pending cases and time to disposition."),
        B(" "),
        H_("Source"),
        B("Harris County District Clerk, Public Datasets: weekly historical criminal extracts, one row per "
          "case filing and disposition event, 2000 to today. Codes are decoded with the clerk's own record layout "
          "and data dictionary. The report window starts in FY2011; older filings are kept so their dispositions "
          "and open status still count."),
        B(" "),
        H_("Privacy"),
        B("Names, birth dates, addresses, person IDs and attorney names are dropped when the files are read. "
          "The report shows counts only."),
        B(" "),
        H_("Pages"),
        B("Overview: filings, dispositions, clearance rate and the pending caseload over time."),
        B("Backlog: how old pending cases are and how long cases take to close."),
        B("Case mix: offense categories, levels and arresting agencies."),
        B("Courts: every criminal court side by side."),
        B("Outcomes: how cases end, and how supervision terms end."),
        B("Data quality: the checks run on every record and what they found."),
        B("Use the Fiscal year and Division filters " +
          ("in the left menu; they apply to every page." if S["header"] == "rail" else
           "at the top right of each page.")),
    ]
    right = [
        H_("Definitions"),
        B("New case: a filing whose instrument is an information, indictment, complaint or reindictment. "
          "Motions to revoke probation or adjudicate guilt are counted separately."),
        B("Clearance rate: cases disposed ÷ new cases filed in the same period."),
        B("Pending: a new case filed on or before the period end and not yet disposed, including inactive "
          "cases such as outstanding warrants."),
        B("Time to disposition: days from filing date to the first disposition."),
        B("Supervision ending: how a deferred adjudication or probation term ended (completed, revoked or "
          "adjudicated, ended unsatisfactorily). Counted per case number across all its filings, because a "
          "revocation is recorded on the motion to revoke and overwrites the original filing's disposition."),
        B("Fiscal year: Texas state fiscal year, September 1 to August 31."),
        B(" "),
        H_("Known limits"),
        B("The extract shows each case's current state, not its full history. Expunged cases are removed by law. "
          "Outcome and offense groups come from keyword rules on the clerk's text, listed in pipeline/02_build_model.py."),
    ]
    about_box = NO_CHROME if "bg" not in S else {**NO_CHROME, "padding": [{"properties": {
        "top": lit("20D"), "bottom": lit("20D"), "left": lit("24D"), "right": lit("24D")}}]}
    p.add("aboutLeft", "textbox", 24, 96, 600, 600, objects=textbox_paragraphs(left), container=about_box)
    p.add("aboutRight", "textbox", 656, 96, 600, 600, objects=textbox_paragraphs(right), container=about_box)
    pages.append(p)
    return pages


def make_theme() -> dict:
    card_bg = S["card"]
    container = {
        "background": [{"show": card_bg is not None, "color": {"solid": {"color": card_bg or SURFACE}},
                        "transparency": 0}],
        "border": [{"show": S["border"], "color": {"solid": {"color": HAIRLINE}}, "radius": S["radius"], "width": 1}],
        "dropShadow": [{"show": False}],
        "padding": ([{"top": S["pad"][0], "bottom": S["pad"][0], "left": S["pad"][1], "right": S["pad"][1]}]
                    if "pad" in S else
                    [{"top": 6, "bottom": 6, "left": 2, "right": 2}] if card_bg is None
                    else [{"top": 10, "bottom": 10, "left": 14, "right": 14}]),
        "title": [{"show": True, "fontColor": {"solid": {"color": INK}},
                   "fontSize": 12 if STYLE == "editorial" else 11,
                   "fontFamily": "Segoe UI Semibold", "alignment": "left"}],
        "subTitle": [{"fontColor": {"solid": {"color": INK_2}}, "fontSize": 9, "fontFamily": "Segoe UI"}],
        "categoryAxis": [{"gridlineShow": False, "labelColor": {"solid": {"color": INK_2}}, "fontSize": 9,
                          "showAxisTitle": False}],
        "valueAxis": [{"gridlineShow": True, "gridlineColor": {"solid": {"color": GRID}},
                       "labelColor": {"solid": {"color": INK_2}}, "fontSize": 9, "showAxisTitle": False}],
        "legend": [{"labelColor": {"solid": {"color": INK_2}}, "fontSize": 9}],
        "labels": [{"color": {"solid": {"color": INK}}, "fontSize": 9}],
    }
    if S["divider"]:
        container["divider"] = [{"show": True, "color": {"solid": {"color": HAIRLINE}}, "width": 1}]
    return {
        "name": f"Docket {STYLE}",
        "dataColors": SERIES,
        "foreground": INK, "foregroundNeutralSecondary": INK_2, "foregroundNeutralTertiary": INK_3,
        "background": SURFACE, "backgroundLight": S["page"], "backgroundNeutral": HAIRLINE,
        "tableAccent": SERIES[0],
        "good": "#0aac23", "neutral": "#fbb315", "bad": "#dc3c3d",
        "maximum": "#0e3d7e", "center": "#efefef", "minimum": "#cce3fd",
        "textClasses": {
            "callout": {"fontSize": 24, "fontFace": "Segoe UI Semibold", "color": INK},
            "title": {"fontSize": 11, "fontFace": "Segoe UI Semibold", "color": INK},
            "header": {"fontSize": 11, "fontFace": "Segoe UI Semibold", "color": INK},
            "label": {"fontSize": 9, "fontFace": "Segoe UI", "color": INK_2},
        },
        "visualStyles": {
            "*": {"*": container},
            "page": {"*": {
                "background": [{"color": {"solid": {"color": S["page"]}}, "transparency": 0}],
                "outspace": [{"color": {"solid": {"color": S["bg"]["page"][1] if "bg" in S else S["page"]}},
                              "transparency": 0}],
            }},
            "tableEx": {"*": {
                "grid": [{"gridVertical": False, "gridHorizontal": True,
                          "gridHorizontalColor": {"solid": {"color": GRID}}, "rowPadding": 4}],
                "columnHeaders": [{"fontColor": {"solid": {"color": INK_2}}, "backColor": {"solid": {"color": SURFACE}},
                                   "fontFamily": "Segoe UI Semibold", "fontSize": 9}],
                "values": [{"fontColorPrimary": {"solid": {"color": INK}},
                            "backColorPrimary": {"solid": {"color": SURFACE}},
                            "fontColorSecondary": {"solid": {"color": INK}},
                            "backColorSecondary": {"solid": {"color": SURFACE}}, "fontSize": 9}],
                "total": [{"fontFamily": "Segoe UI Semibold", "backColor": {"solid": {"color": S["page"]}}}],
            }},
        },
    }


# Visuals that sit on a drawn card (charts, tables, headline tiles, About text).
CARD_TYPES = {"lineChart", "areaChart", "clusteredColumnChart", "clusteredBarChart", "stackedAreaChart",
              "hundredPercentStackedBarChart", "hundredPercentStackedColumnChart", "tableEx", "cardVisual"}


def render_background(page: Page) -> "Image.Image":
    """Draw a page background at 2x: gradient, glow, header panel or rail, and a rounded card
    with a soft shadow exactly behind every chart, table and headline tile."""
    import numpy as np
    from PIL import Image, ImageDraw, ImageFilter

    bg, k = S["bg"], 2
    W, H = (1280 + S["rail"]) * k, 720 * k
    rgb = lambda h: tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))  # noqa: E731

    def gradient(w, h, c1, c2, horizontal=False, diagonal=False):
        a, b = np.array(rgb(c1), float), np.array(rgb(c2), float)
        if diagonal:
            t = (np.linspace(0, 1, w)[None, :] * 0.6 + np.linspace(0, 1, h)[:, None] * 0.4)
        elif horizontal:
            t = np.repeat(np.linspace(0, 1, w)[None, :], h, 0)
        else:
            t = np.repeat(np.linspace(0, 1, h)[:, None], w, 1)
        return Image.fromarray((a + (b - a) * t[..., None]).astype("uint8"), "RGB")

    def tint(base, hexcolor, mask):
        """Lay a solid color over base through a (blurred) grayscale mask: no dark fringes."""
        return Image.composite(Image.new("RGBA", base.size, rgb(hexcolor) + (255,)), base, mask)

    img = gradient(W, H, *bg["page"], diagonal=True).convert("RGBA")
    for fx, fy, fr, col, alpha in bg.get("glow", []):  # soft radial light
        mask = Image.new("L", (W, H), 0)
        r, cx, cy = fr * W, fx * W, fy * H
        ImageDraw.Draw(mask).ellipse((cx - r, cy - r * 0.7, cx + r, cy + r * 0.7), fill=alpha)
        img = tint(img, col, mask.filter(ImageFilter.GaussianBlur(r * 0.45)))
    if "hero" in bg and S["header"] == "band":
        hh = page.band_h * k
        img.paste(gradient(W, hh, *bg["hero"], horizontal=True), (0, 0))
        if bg.get("pattern"):  # faint dot grid fading in toward the right
            layer = Image.new("RGBA", (W, hh), (0, 0, 0, 0))
            d = ImageDraw.Draw(layer)
            step = 18 * k
            for x in range(W // 2, W, step):
                a = int(34 * (x - W / 2) / (W / 2))
                for y in range(step // 2, hh, step):
                    d.ellipse((x - 2, y - 2, x + 2, y + 2), fill=(255, 255, 255, a))
            img.alpha_composite(layer, (0, 0))
    corner = S.get("corner")
    if corner == "sweep":  # crisp wedge from the top-left corner
        mask = Image.new("L", (W, H), 0)
        ImageDraw.Draw(mask).polygon([(0, 0), (int(W * 0.3), 0), (0, int(H * 0.42))], fill=255)
        img = tint(img, bg["sweep"], mask.filter(ImageFilter.GaussianBlur(k)))
    elif corner == "triangle":  # soft diamond rising from the bottom left, crisp mark in the corner
        mask = Image.new("L", (W, H), 0)
        cx, cy, r = 0.04 * W, 1.02 * H, 0.62 * H
        ImageDraw.Draw(mask).polygon([(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)], fill=255)
        img = tint(img, bg["sweep"], mask.filter(ImageFilter.GaussianBlur(28 * k)))
        accent = SERIES[0]
        d = ImageDraw.Draw(img)
        d.polygon([(0, 0), (54 * k, 0), (0, 54 * k)], fill=rgb(accent) + (255,))
        tx = S.get("title_x", 20)  # line-chart glyph and a divider just left of the title
        pts = [(40, 38), (46, 30), (51, 34), (60, 22)]
        d.line([(x * k, y * k) for x, y in pts], fill=rgb(accent) + (255,), width=2 * k, joint="curve")
        d.line([((tx - 8) * k, 16 * k), ((tx - 8) * k, 42 * k)], fill=rgb(S["nav"]["outline"]) + (255,), width=k)
    if "rail" in bg and S["rail"]:
        img.paste(gradient(S["rail"] * k, H, *bg["rail"]), (0, 0))
        d = ImageDraw.Draw(img)
        if bg.get("rail_line"):
            d.line([(S["rail"] * k - k, 0), (S["rail"] * k - k, H)], fill=rgb(bg["rail_line"]) + (255,), width=k)
        if bg.get("wave"):  # three thin gold waves between the filters and the footer
            import math
            layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            ld = ImageDraw.Draw(layer)
            rw = S["rail"] * k
            for j, a in enumerate((200, 120, 60)):
                c = bg["wave"][0] if j == 0 else bg["wave"][1]
                pts = [(x, (578 + j * 12) * k + 14 * k * math.sin(2 * math.pi * x / rw * 1.1 + j * 0.6))
                       for x in range(0, rw, 4)]
                ld.line(pts, fill=rgb(c) + (a,), width=2 * k if j == 0 else k)
            img.alpha_composite(layer)
    if S.get("track") and hasattr(page, "track"):  # dark rounded track behind the header pills
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        x0, y0, x1, y1 = (v * k for v in page.track)
        ImageDraw.Draw(layer).rounded_rectangle((x0, y0, x1, y1), (y1 - y0) // 2, fill=(8, 9, 10, 170))
        img.alpha_composite(layer)

    rects, tiles = [], []
    if bg.get("rail_panel"):
        rects.append((12 * k, 12 * k, (S["rail"] - 6) * k, 708 * k))
    for v in page.visuals:
        vt, pos = v["visual"]["visualType"], v["position"]
        if v["name"].startswith("spark"):  # sparklines sit inside their tile
            continue
        if vt in CARD_TYPES or v["name"] in ("aboutLeft", "aboutRight"):
            r_ = (pos["x"] * k, pos["y"] * k, (pos["x"] + pos["width"]) * k, (pos["y"] + pos["height"]) * k)
            rects.append(r_)
            if v["name"].startswith("kpi") and vt == "cardVisual":
                tiles.append((r_, v["visual"]["query"]["queryState"]["Data"]["projections"][0]["displayName"]))
    alpha, blur, dy = bg["shadow"]
    mask = Image.new("L", (W, H), 0)
    sd = ImageDraw.Draw(mask)
    rad = bg["radius"] * k
    for x0, y0, x1, y1 in rects:  # shadow sits a little inside the card so gutters stay clean
        sd.rounded_rectangle((x0 + 4 * k, y0 + dy * k, x1 - 4 * k, y1 + dy * k), rad, fill=alpha)
    img = tint(img, bg.get("shadow_color", "#0F172A"), mask.filter(ImageFilter.GaussianBlur(blur * k / 2)))
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))  # cards may be translucent (graphite)
    ld = ImageDraw.Draw(layer)
    ca = bg.get("card_alpha", 255)
    for r_ in rects:
        ld.rounded_rectangle(r_, rad, fill=rgb(bg["card"]) + (ca,), outline=rgb(bg["card_border"]) + (ca,), width=k)
    img.alpha_composite(layer)
    if S.get("icons"):  # a tinted badge with a line icon at the top right of each headline tile
        d = ImageDraw.Draw(img)
        accent, card = rgb(SERIES[0]), rgb(bg["card"])
        badge = tuple(round(c * 0.2 + b * 0.8) for c, b in zip(accent, card)) + (255,)
        for (x0, y0, x1, y1), label in tiles:
            bs = 34 * k
            bx0, by0 = x1 - 16 * k - bs, y0 + 16 * k
            if S["icons"] == "round":
                d.ellipse((bx0, by0, bx0 + bs, by0 + bs), fill=badge)
            else:
                d.rounded_rectangle((bx0, by0, bx0 + bs, by0 + bs), 9 * k, fill=badge)
            draw_icon(d, icon_for(label), bx0 + bs / 2, by0 + bs / 2, 8 * k, accent + (255,), max(2, round(1.6 * k)))
    return img.convert("RGB")


ICON_RULES = [("within", "calendar"), ("over 1 year", "hourglass"), ("checked", "doc"), ("with issues", "alert"),
              ("issue rate", "percent"), ("duplicates", "copy"), ("motions", "refresh"), ("felony", "layers"),
              ("misdemeanor", "layers"), ("filed", "doc"), ("clearance", "gauge"), ("pending", "stack"),
              ("median", "clock"), ("dismissed", "x"), ("convicted", "scale"), ("deferred", "pause"),
              ("supervision", "flag"), ("disposed", "check")]


def icon_for(label: str) -> str:
    low = label.lower()
    return next((icon for key, icon in ICON_RULES if key in low), "doc")


def draw_icon(d, kind, cx, cy, s, col, w):
    """Simple line icons drawn with PIL, centered on (cx, cy), half-size s."""
    def L(*pts):
        d.line([(cx + x * s, cy + y * s) for x, y in pts], fill=col, width=w, joint="curve")

    def box(x0, y0, x1, y1):
        return (cx + x0 * s, cy + y0 * s, cx + x1 * s, cy + y1 * s)

    def poly(*pts):
        d.polygon([(cx + x * s, cy + y * s) for x, y in pts], outline=col, width=w)

    if kind == "doc":
        d.rounded_rectangle(box(-0.75, -1, 0.75, 1), s * 0.25, outline=col, width=w)
        for y in (-0.4, 0, 0.4):
            L((-0.38, y), (0.38, y))
    elif kind == "check":
        d.ellipse(box(-1, -1, 1, 1), outline=col, width=w)
        L((-0.45, 0.02), (-0.1, 0.38), (0.5, -0.35))
    elif kind == "gauge":
        d.arc(box(-1, -0.8, 1, 1.2), 180, 360, fill=col, width=w)
        L((0, 0.2), (0.5, -0.4))
        d.ellipse(box(-0.16, 0.04, 0.16, 0.36), fill=col)
    elif kind == "clock":
        d.ellipse(box(-1, -1, 1, 1), outline=col, width=w)
        L((0, -0.55), (0, 0), (0.4, 0.25))
    elif kind == "hourglass":
        L((-0.65, -1), (0.65, -1))
        L((-0.65, 1), (0.65, 1))
        L((-0.5, -1), (0.5, 1))
        L((0.5, -1), (-0.5, 1))
    elif kind == "stack":
        for y in (-0.7, 0, 0.7):
            d.rounded_rectangle(box(-0.95, y - 0.24, 0.95, y + 0.24), s * 0.12, outline=col, width=w)
    elif kind == "layers":
        poly((0, -1), (1, -0.45), (0, 0.1), (-1, -0.45))
        L((-1, 0.05), (0, 0.6), (1, 0.05))
        L((-1, 0.5), (0, 1.05), (1, 0.5))
    elif kind == "x":
        d.ellipse(box(-1, -1, 1, 1), outline=col, width=w)
        L((-0.4, -0.4), (0.4, 0.4))
        L((0.4, -0.4), (-0.4, 0.4))
    elif kind == "scale":
        L((0, -1), (0, 0.9))
        L((-0.5, 0.95), (0.5, 0.95))
        L((-0.9, -0.65), (0.9, -0.65))
        for sx in (-0.9, 0.9):
            L((sx - 0.35, -0.05), (sx, -0.65), (sx + 0.35, -0.05))
            L((sx - 0.42, -0.05), (sx + 0.42, -0.05))
    elif kind == "pause":
        d.ellipse(box(-1, -1, 1, 1), outline=col, width=w)
        L((-0.25, -0.4), (-0.25, 0.4))
        L((0.25, -0.4), (0.25, 0.4))
    elif kind == "flag":
        L((-0.6, -1), (-0.6, 1))
        poly((-0.6, -1), (0.8, -0.6), (-0.6, -0.15))
    elif kind == "alert":
        poly((0, -1), (1, 0.85), (-1, 0.85))
        L((0, -0.3), (0, 0.25))
        d.ellipse(box(-0.11, 0.45, 0.11, 0.67), fill=col)
    elif kind == "percent":
        L((0.7, -0.85), (-0.7, 0.85))
        d.ellipse(box(-0.9, -0.9, -0.3, -0.3), outline=col, width=w)
        d.ellipse(box(0.3, 0.3, 0.9, 0.9), outline=col, width=w)
    elif kind == "copy":
        d.rounded_rectangle(box(-0.95, -0.45, 0.45, 1), s * 0.2, outline=col, width=w)
        L((-0.5, -0.9), (0.95, -0.9), (0.95, 0.55))
    elif kind == "refresh":
        d.arc(box(-0.9, -0.9, 0.9, 0.9), 40, 320, fill=col, width=w)
        d.polygon([(cx + 0.95 * s, cy - 0.95 * s), (cx + 0.95 * s, cy - 0.2 * s), (cx + 0.25 * s, cy - 0.45 * s)],
                  fill=col)
    elif kind == "calendar":
        d.rounded_rectangle(box(-0.95, -0.7, 0.95, 0.95), s * 0.2, outline=col, width=w)
        L((-0.95, -0.22), (0.95, -0.22))
        L((-0.45, -1), (-0.45, -0.5))
        L((0.45, -1), (0.45, -0.5))


def build_report(as_of: str):
    d = RPT / "definition"
    write(RPT / "definition.pbir", json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definitionProperties/2.0.0/schema.json",
        "version": "4.0", "datasetReference": {"byPath": {"path": f"../{NAME}.SemanticModel"}}}, indent=2))
    write(RPT / "StaticResources" / "RegisteredResources" / "docket-theme.json", json.dumps(make_theme(), indent=2))
    write(d / "version.json", json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/versionMetadata/1.0.0/schema.json",
        "version": "2.0.0"}, indent=2))
    pages = build_pages(as_of)
    images = []
    if "bg" in S:  # one generated background per page
        for p in pages:
            name = f"bg_{p.key}.png"
            path = RPT / "StaticResources" / "RegisteredResources" / name
            path.parent.mkdir(parents=True, exist_ok=True)
            render_background(p).save(path, optimize=True)
            images.append({"name": name, "path": name, "type": "Image"})
    write(d / "report.json", json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/report/3.0.0/schema.json",
        "themeCollection": {
            "baseTheme": {"name": "CY24SU10", "reportVersionAtImport": {"visual": "1.8.97", "report": "2.0.97", "page": "1.3.97"},
                          "type": "SharedResources"},
            "customTheme": {"name": "docket-theme.json", "reportVersionAtImport": {"visual": "1.8.97", "report": "2.0.97", "page": "1.3.97"},
                            "type": "RegisteredResources"}},
        "resourcePackages": [
            {"name": "SharedResources", "type": "SharedResources",
             "items": [{"name": "CY24SU10", "path": "BaseThemes/CY24SU10.json", "type": "BaseTheme"}]},
            {"name": "RegisteredResources", "type": "RegisteredResources",
             "items": [{"name": "docket-theme.json", "path": "docket-theme.json", "type": "CustomTheme"}] + images}],
        "settings": {"useStylableVisualContainerHeader": True, "defaultFilterActionIsDataFilter": True,
                     "defaultDrillFilterOtherVisuals": True, "allowChangeFilterTypes": True,
                     "useEnhancedTooltips": True},
    }, indent=2))
    write(d / "pages" / "pages.json", json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/pagesMetadata/1.0.0/schema.json",
        "pageOrder": [p.key for p in pages], "activePageName": pages[0].key}, indent=2))
    for p in pages:
        page_json = {"$schema": PAGE_SCHEMA, "name": p.key, "displayName": PAGE_NAMES[p.key],
                     "displayOption": "FitToPage", "height": 720, "width": 1280 + S["rail"]}
        if images:
            name = f"bg_{p.key}.png"
            page_json["objects"] = {
                "background": [{"properties": {"image": {"image": {
                    "name": lit(f"'{name}'"),
                    "url": {"expr": {"ResourcePackageItem": {"PackageName": "RegisteredResources",
                                                             "PackageType": 1, "ItemName": name}}},
                    "scaling": lit("'Fit'")}}, "transparency": lit("0D")}}],
                "outspace": [{"properties": {"color": color(S["bg"]["page"][1]), "transparency": lit("0D")}}]}
        write(d / "pages" / p.key / "page.json", json.dumps(page_json, indent=2))
        for v in p.visuals:
            write(d / "pages" / p.key / "visuals" / v["name"] / "visual.json", json.dumps(v, indent=2))
    return pages


def write_dictionary():
    """docs/data_dictionary.md, generated from TABLES, MEASURES and RELATIONSHIPS so it never drifts."""
    lines = ["# Data dictionary", "",
             "Generated by `pipeline/03_generate_pbip.py` from the model definition. Do not edit by hand.", "",
             "## Tables", ""]
    for name, spec in TABLES.items():
        lines += [f"### {name}", "", spec["desc"], "", f"Source file: `data/model/{spec['file']}`", "",
                  "| Column | Type | Notes |", "|---|---|---|"]
        for c in spec["cols"]:
            notes = []
            if c["key"]:
                notes.append("key")
            if c["hidden"]:
                notes.append("hidden in the report")
            if c["sort_by"]:
                notes.append(f"sorted by {c['sort_by']}")
            lines.append(f"| {c['name']} | {c['dtype']} | {', '.join(notes)} |")
        lines.append("")
    lines += ["## Relationships", "", "| From (many) | To (one) | Active |", "|---|---|---|"]
    for t1, c1, t2, c2, active in RELATIONSHIPS:
        lines.append(f"| {t1}[{c1}] | {t2}[{c2}] | {'yes' if active else 'no (used by USERELATIONSHIP)'} |")
    lines += ["", "## Measures", ""]
    for table, measures in MEASURES.items():
        for m_name, folder, fmt, desc, dax in measures:
            lines += [f"### {m_name}", "", f"*{table}, {folder}.* {desc}", "", "```dax", quote_tables(dax), "```", ""]
    write(ROOT / "docs" / "data_dictionary.md", "\n".join(lines))


def main():
    import argparse
    global STYLE, S, PBI, SM, RPT, PARTIAL_FY
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--style", choices=sorted(STYLES), default="navyrail", help="visual style (default: navyrail)")
    ap.add_argument("--out", type=Path, default=PBI, help="folder for the .pbip project (default: powerbi/)")
    args = ap.parse_args()
    STYLE, S = args.style, STYLES[args.style]
    PBI = args.out.resolve()
    SM, RPT = PBI / f"{NAME}.SemanticModel", PBI / f"{NAME}.Report"
    if S.get("dark") or "pal" in S:
        use_palette()
    if "pal" in S:  # themed: the theme names its own normal and problem-year colors
        ok, bad = S["pal"]["clear_ok"], S["pal"]["clear_bad"]
    elif S["accent"]:  # editorial: only the problem years get color
        ok, bad = CONTEXT_GRAY, SERIES[1]
    else:
        ok, bad = SERIES[0], SERIES[1]
    MEASURES["Cases"] = [m if m[0] != "Clearance Color" else
                         (m[0], m[1], m[2], m[3], f"IF ( [Clearance Rate] < 0.95, \"{bad}\", \"{ok}\" )")
                         for m in MEASURES["Cases"]]
    summary = json.loads((MODEL_DATA / "build_summary.json").read_text())
    import datetime as dt
    fmt = lambda d: dt.date.fromisoformat(d).strftime("%b %d, %Y").replace(" 0", " ")  # noqa: E731
    as_of = f"Through {fmt(summary['report_end'])}"
    end = dt.date.fromisoformat(summary["report_end"])
    if end.month != 8:  # the latest fiscal year (Sep to Aug) is not complete yet
        fy_start = dt.date(end.year if end.month >= 9 else end.year - 1, 9, 1)
        PARTIAL_FY = f"FY{(fy_start.year + 1) % 100:02d} is partial ({fy_start:%b} to {end:%b %Y})."
    for path in (SM, RPT):
        if path.exists():
            shutil.rmtree(path)
    build_semantic_model()
    write_dictionary()
    pages = build_report(as_of)
    write(PBI / f"{NAME}.pbip", json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/pbip/pbipProperties/1.0.0/schema.json",
        "version": "1.0", "artifacts": [{"report": {"path": f"{NAME}.Report"}}],
        "settings": {"enableAutoRecovery": True}}, indent=2))
    write(PBI / ".gitignore", "**/.pbi/localSettings.json\n**/.pbi/cache.abf\n")
    n_vis = sum(len(p.visuals) for p in pages)
    print(f"Wrote {PBI / (NAME + '.pbip')}: {len(TABLES)} tables, "
          f"{sum(len(v) for v in MEASURES.values())} measures, {len(RELATIONSHIPS)} relationships, "
          f"{len(pages)} pages, {n_vis} visuals")


if __name__ == "__main__":
    main()
