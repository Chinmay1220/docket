# Docket: Harris County criminal court analytics

A Power BI report on 16 years of criminal cases in Harris County, Texas (the state's largest
county), built from the District Clerk's public case-level extract. It measures the courts
the way the Texas Office of Court Administration does: filings, dispositions, clearance rate,
age of pending cases and time to disposition. It also includes a data-quality audit of the source.

![Overview page](docs/screenshots/overview.png)

Other pages: [Backlog](docs/screenshots/backlog.png) · [Case mix](docs/screenshots/case_mix.png) · [Courts](docs/screenshots/courts.png) · [Outcomes](docs/screenshots/outcomes.png) · [Data quality](docs/screenshots/data_quality.png) · [About](docs/screenshots/about.png)

## What the data shows

- **The backlog grew 2.5 times and has not fully recovered.** Pending cases rose from 50,059 when
  Hurricane Harvey flooded the courthouse in August 2017 to a peak of 123,708 in May 2021, after COVID
  closed the courts. They are 73,762 now: 40% below the peak, but still 47% above August 2017.
- **Courts have cleared more than they received every year since FY2022.** The clearance rate fell
  to 65.7% in FY2020 and has been between 102% and 117% each year since.
- **Cases took 6.5 times longer to close at the worst point.** Median days from filing to disposition
  went from 55 in FY2011 to 361 in FY2021, and were back to 132 in FY2026.
- **Dismissals became the most common outcome.** They rose from 27% of dispositions in FY2011 to
  about two thirds since FY2020.
- **About a third of deferred adjudication terms end in revocation.** For terms given FY2011 to FY2021:
  55% completed, 34% revoked or adjudicated guilty and 8% ended unsatisfactorily.

## Pages

| Page | Question it answers |
|---|---|
| Overview | Are the courts keeping up with new cases? |
| Backlog | How many cases are open, how old are they, and how long do cases take? |
| Case mix | What offenses are filed, at what level, and by which agencies? |
| Courts | How do the 45 criminal courts (16 county, 29 district) compare? |
| Outcomes | How do cases end, and how do probation and deferred adjudication terms end? |
| Data quality | Which records fail which checks, and why it matters |
| About | Sources, definitions and known limits |

The left menu links the pages and holds the Fiscal year and Division (felony or misdemeanor) filters,
which apply to every page. Fiscal years follow the Texas state fiscal year, September 1 to August 31.

## How it works

```
District Clerk website ──► 01_download.py ──► data/raw/*.txt          (3.1 million rows, 51 columns)
                          02_build_model.py ──► data/model/*.parquet   (star schema, DuckDB SQL)
                        03_generate_pbip.py ──► powerbi/Docket.pbip     (model and report as code)
```

1. **Download.** `01_download.py` reads the clerk's Public Datasets page and downloads the weekly
   historical criminal files. No login is needed.
2. **Build.** `02_build_model.py` loads the files with DuckDB and drops personal fields as they are
   read. It decodes the clerk's codes with their own data dictionary, folds disposition events into
   one row per filing, runs 12 data-quality rules on every filing, and writes a star schema to Parquet.
   That schema has four fact tables (cases, monthly pending snapshots, supervision terms and
   data-quality flags) and 12 lookup tables.
3. **Generate.** `03_generate_pbip.py` writes the Power BI Project as text: the semantic model in TMDL
   (16 tables, 20 relationships, 25 DAX measures) and the report in PBIR (7 pages). It also writes
   [docs/data_dictionary.md](docs/data_dictionary.md). Because the report is generated, every chart,
   measure and color is reviewable in a pull request. The look is generated too: `--style` picks one of
   13 designs, from plain white cards to dark themes ([all 13](docs/designs.jpg)). The default is
   `navyrail`. Every chart palette was checked for color-blind separation and contrast on its own
   card color.

## Run it

Requirements: Python 3.10+, Power BI Desktop (Windows), about 2 GB of disk space.

```bash
pip install duckdb pandas pyarrow openpyxl
python pipeline/01_download.py              # all years from 2000; about 1.3 GB
python pipeline/02_build_model.py           # about 40 seconds
python pipeline/03_generate_pbip.py
```

Open `powerbi/Docket.pbip` in Power BI Desktop and click **Refresh**. If you cloned the repo somewhere
other than `C:\Users\sawan\docket`, first change the `DataFolder` parameter in Transform data
(Home > Transform data > Edit parameters) to your `data/model/` folder.

## Data quality

The source file needed two corrections before any number could be trusted. Both are explained in the
[data quality memo](docs/data_quality_memo.md):

- **Rows are events, not cases.** A probation case gets a second row when the term ends. Counting rows
  would overstate filings by 15%.
- **A revocation overwrites the original disposition.** Measured from original filings, over 90% of
  deferred adjudication terms look completed. Measured per case number across all filings, 55% are.

The Data quality page tracks all 12 rules. 11.8% of filings fail at least one rule, mostly because of
blank attorney or offense-degree fields.

## Privacy

The public extract includes defendant names, birth dates, addresses and person IDs. The pipeline never
stores them. It keeps a hash of each raw row only to detect exact duplicates. The report shows counts,
never individual cases.

## Known limits

- The extract shows each case's current state, so a case's earlier statuses are not available.
- Expunged and sealed cases are removed from the source by law.
- Offense categories and outcome groups come from keyword rules on the clerk's text. The rules are in
  `pipeline/02_build_model.py`.
- The latest fiscal year is partial. The report labels it on every fiscal-year chart.

## Source

Harris County District Clerk, [Public Datasets](https://hcdistrictclerk.com/common/e-services/PublicDatasets.aspx),
weekly historical criminal extract dated December 12, 2026.
