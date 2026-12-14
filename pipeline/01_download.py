"""Download Harris County District Clerk public criminal datasets.

The clerk's Public Datasets page serves files through an ASP.NET postback
(no login needed). File names carry a weekly date stamp, so we read the page
first and pick the current names by pattern.

Usage:  python pipeline/01_download.py [--years 2015]
"""
import argparse
import html
import http.cookiejar
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

URL = "https://hcdistrictclerk.com/common/e-services/PublicDatasets.aspx"
BUTTON = "ctl00$ctl00$ctl00$ContentPlaceHolder1$ContentPlaceHolder2$ContentPlaceHolder2$buttonDownload"
RAW = Path(__file__).resolve().parents[1] / "data" / "raw"

# Weekly historical criminal extracts are split into 5-year filing windows.
HIST_WINDOWS = ["2000-2004", "2005-2009", "2010-2014", "2015-2019", "2020-2024", "2025-Current"]
DICTIONARY = "Criminal\\Weekly_Hist Crim Rec Layout-Data Dict.xlsx"


def opener():
    jar = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    op.addheaders = [("User-Agent", "Mozilla/5.0 (docket portfolio pipeline)")]
    return op


def form_fields(page: str) -> dict:
    def field(name):
        m = re.search(r'name="%s"[^>]*value="([^"]*)"' % re.escape(name), page) or re.search(
            r'value="([^"]*)"[^>]*name="%s"' % re.escape(name), page)
        return html.unescape(m.group(1)) if m else ""

    keys = ["__EVENTTARGET", "__EVENTARGUMENT", "__VIEWSTATE", "__VIEWSTATEGENERATOR",
            "__EVENTVALIDATION", "__PREVIOUSPAGE"]
    data = {k: field(k) for k in keys}
    data[BUTTON] = field(BUTTON) or "Download"
    return data


def download(op, page: str, server_path: str, dest: Path):
    data = form_fields(page)
    data["hiddenDownloadFile"] = server_path
    with op.open(URL, urllib.parse.urlencode(data).encode(), timeout=600) as r, open(dest, "wb") as out:
        total = 0
        while chunk := r.read(1 << 20):
            out.write(chunk)
            total += len(chunk)
    print(f"  {dest.name}: {total / 1e6:,.1f} MB", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--years", type=int, default=2000, help="first filing year to download")
    ap.add_argument("--refresh", action="store_true",
                    help="re-download files that already exist (the clerk updates them weekly)")
    args = ap.parse_args()
    RAW.mkdir(parents=True, exist_ok=True)

    op = opener()
    page = op.open(URL, timeout=60).read().decode("utf-8", "replace")
    # The page's JavaScript writes paths as 'Criminal\\File.txt'; the server wants one backslash.
    available = {p.replace("\\\\", "\\") for p in re.findall(r"DownloadDoc\('([^']+)'\)", page)}

    wanted = [DICTIONARY]
    for window in HIST_WINDOWS:
        start = int(window[:4])
        if start + 4 < args.years:
            continue
        pat = re.compile(r"Criminal\\Historical_Criminal_\(%s\)_\d{8}\.txt" % re.escape(window))
        hits = sorted(p for p in available if pat.fullmatch(p))
        if not hits:
            sys.exit(f"Could not find historical file for {window} on the page")
        wanted.append(hits[-1])

    print(f"Downloading {len(wanted)} files to {RAW}")
    for server_path in wanted:
        name = server_path.split("\\")[-1]
        # Stable local names: drop the weekly date stamp.
        name = re.sub(r"_\d{8}(?=\.txt$)", "", name)
        dest = RAW / name
        if dest.exists() and dest.stat().st_size > 0 and not args.refresh:
            print(f"  {name}: already downloaded (use --refresh to update)")
            continue
        download(op, page, server_path, dest)

    # Record the extract date so the model can say "data as of ...".
    stamps = re.findall(r"Historical_Criminal_\([^)]*\)_(\d{8})\.txt", " ".join(wanted))
    if stamps:
        (RAW / "extract_date.txt").write_text(max(stamps))


if __name__ == "__main__":
    main()
