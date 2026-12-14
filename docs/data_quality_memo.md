# Data quality memo: Harris County criminal case extract

**To:** Court data team
**Re:** Checks run on the District Clerk's public criminal extract (filings FY2011 to Nov 30, 2026)
**Source file date:** Dec 12, 2026

## Summary

I checked 1,601,555 case filings against 12 rules. 189,733 (11.8%) failed at least one. Most failures
are low severity: fields that are blank or inconsistent but don't change the caseload counts. Two
findings do change the numbers and need a rule in any report built on this extract:

1. **The extract has one row per disposition event, not one per case.** About 404,000 rows are a
   second or later event on the same filing, such as a deferred adjudication term ending.
   Counting rows as cases overstates the number of filings by 15% (3.13 million rows, 2.72 million filings). The model folds the events into one
   row per filing: the first event is the disposition and the latest one is kept as the "later event".
2. **When supervision is revoked, the original filing's disposition is overwritten.** The revocation is
   recorded on the motion to adjudicate or revoke (instrument MAJ or MRP). The original filing then
   shows the new outcome, usually "CONVICTION-PLEA OF GUILTY". Measured from original filings alone,
   over 90% of deferred adjudication terms look completed. Measured per case number across all its
   filings, the true figure for terms sentenced FY2011 to FY2021 is **55% completed, 34% revoked or
   adjudicated, 8% ended unsatisfactorily**.

There were no exact duplicate rows.

## What the rules found

| Rule | Severity | Records | What to do |
|---|---|---:|---|
| No attorney on disposed case | Low | 86,383 | Ask whether waived-counsel cases are recorded differently from missing data. |
| Level does not match court | Low | 76,393 | Almost all are misdemeanor-level offenses in district (felony) courts, which fits felony charges reduced after filing. Confirm with the clerk. |
| Offense degree missing | Low | 22,012 | Felony or misdemeanor is recorded without the degree or class. |
| Non-specific outcome | Low | 10,315 | "CASE DISPOSED" or "Unknown" can't be mapped to an OCA disposition category. |
| Closed without disposition date | High | 9,127 | Closed status with no date, so the case is never counted as disposed. Send this list to the clerk. |
| Conflicting same-day outcomes | Medium | 4,505 | Two different outcomes on the same date. The model keeps the more specific one. |
| Offense after filing | High | 336 | Offense date is later than the filing date, which is likely a keying error. |
| Disposed before filed | High | 7 | Impossible dates, so these are left out of time-to-disposition figures. |
| Offense not recorded | Medium | 1 | |

The three remaining rules (exact duplicates, dates in the future, and a disposition date without an outcome) found nothing.

## Parser rejects

The source has 3,129,380 rows. 509 (0.02%) could not be parsed because of stray tab characters inside
free-text fields. They are logged by DuckDB's reject table and left out.

## Recommendations

1. Report caseload on folded filings, never on raw rows.
2. Measure supervision outcomes per case number across all filings, or ask the clerk for a field that keeps the original sentence.
3. Send the 9,127 "closed without disposition date" cases to the clerk for correction. They are the only failures that change clearance rates.
4. Re-run the checks on each weekly extract and track the issue rate over time on the report's Data quality page.
