"""Deploy Docket to Microsoft Fabric.

Creates or updates one Fabric workspace on your Fabric trial capacity, holding:

- a Lakehouse ("docket")
- a notebook that downloads the clerk's extract, runs pipeline/01 and 02 and writes Delta tables
- a Direct Lake semantic model converted from powerbi/Docket.SemanticModel
- the 7 page report from powerbi/Docket.Report
- a weekly schedule for the notebook

The first run opens a browser window to sign in. The sign-in is cached in ~/.docket so later runs
don't ask again. Running it again updates every item in place.

Usage:
    python pipeline/05_deploy_fabric.py               # everything
    python pipeline/05_deploy_fabric.py --skip-run    # keep the tables already in the Lakehouse
    python pipeline/05_deploy_fabric.py --upload-raw  # also copy data/raw to the Lakehouse (fallback
                                                      # when Fabric can't reach the clerk's site)
"""

import argparse
import base64
import datetime as dt
import json
import re
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import quote

import requests
from azure.identity import AuthenticationRecord, InteractiveBrowserCredential, TokenCachePersistenceOptions

ROOT = Path(__file__).resolve().parents[1]
PBI = ROOT / "powerbi"
FABRIC_API = "https://api.fabric.microsoft.com/v1"
PBI_API = "https://api.powerbi.com/v1.0/myorg"
SCOPES = {
    "fabric": "https://api.fabric.microsoft.com/.default",
    "storage": "https://storage.azure.com/.default",
    "pbi": "https://analysis.windows.net/powerbi/api/.default",
}
STATE = Path.home() / ".docket"

WORKSPACE_NAME = "Docket Harris County courts"
WORKSPACE_DESCRIPTION = ("Harris County criminal court analytics, built from the District Clerk's public extract. "
                         "Code: github.com/Chinmay1220/docket")
LAKEHOUSE_NAME = "docket"
NOTEBOOK_NAME = "Build lakehouse tables"
MODEL_NAME = "Docket"
REPORT_NAME = "Docket"
ONELAKE_VERSION = {"x-ms-version": "2023-11-03"}


def log(*args):
    print(*args, flush=True)


class Fabric:
    """Signed-in HTTP session for the Fabric, OneLake and Power BI APIs."""

    def __init__(self):
        STATE.mkdir(exist_ok=True)
        record_file = STATE / "fabric_auth.json"
        cache = TokenCachePersistenceOptions(name="docket-fabric")
        if record_file.exists():
            record = AuthenticationRecord.deserialize(record_file.read_text())
            self.cred = InteractiveBrowserCredential(cache_persistence_options=cache, authentication_record=record)
        else:
            self.cred = InteractiveBrowserCredential(cache_persistence_options=cache, timeout=1800)
            log("Opening a browser window: sign in with the account that has the Fabric trial (30 minutes).")
            record = self.cred.authenticate(scopes=[SCOPES["fabric"]])
            record_file.write_text(record.serialize())
        log(f"Signed in as {record.username}")
        self.tokens = {}
        self.http = requests.Session()

    def token(self, kind):
        tok = self.tokens.get(kind)
        if tok is None or tok.expires_on - time.time() < 300:
            tok = self.cred.get_token(SCOPES[kind])
            self.tokens[kind] = tok
        return tok.token

    def request(self, method, url, kind="fabric", body=None, data=None, headers=None, ok=(200, 201, 202)):
        if not url.startswith("http"):
            url = FABRIC_API + url
        for attempt in range(8):
            h = {"Authorization": f"Bearer {self.token(kind)}", **(headers or {})}
            r = self.http.request(method, url, headers=h, json=body, data=data, timeout=600)
            retry = r.status_code == 429 or r.status_code >= 500
            if retry and attempt < 7:
                wait = int(r.headers.get("Retry-After") or 10 * (attempt + 1))
                log(f"  {r.status_code} on {method} {url.split('?')[0]}; retrying in {wait}s")
                time.sleep(wait)
                continue
            break
        if r.status_code not in ok:
            raise RuntimeError(f"{method} {url} -> {r.status_code}: {r.text[:1500]}")
        return r

    def call(self, method, url, kind="fabric", body=None, ok=(200, 201, 202)):
        """JSON call; waits for Fabric long-running operations and returns their result."""
        r = self.request(method, url, kind=kind, body=body, ok=ok)
        location = r.headers.get("Location", "")
        if r.status_code == 202 and "/operations/" in location:
            return self.wait_operation(location, int(r.headers.get("Retry-After") or 5))
        return r.json() if r.content else {}

    def wait_operation(self, location, delay):
        while True:
            time.sleep(delay)
            state = self.request("GET", location).json()
            status = state.get("status")
            if status == "Succeeded":
                try:
                    return self.request("GET", location + "/result").json()
                except RuntimeError:
                    return {}
            if status in ("Failed", "Undefined"):
                raise RuntimeError(f"Operation failed: {json.dumps(state)[:1500]}")
            delay = 5

    def list(self, url):
        items = []
        while url:
            page = self.call("GET", url)
            items += page.get("value", [])
            url = page.get("continuationUri")
        return items


def part(path, data):
    return {"path": path, "payload": base64.b64encode(data).decode(), "payloadType": "InlineBase64"}


def snake(name):
    return re.sub(r"[^0-9a-z]+", "_", name.lower()).strip("_")


# ---------------------------------------------------------------- workspace, lakehouse, files

def trial_capacity(fab):
    """Your own Fabric trial: an active trial capacity where you are the capacity admin.

    Organizations often let everyone assign workspaces to other people's trials. Those are skipped,
    because a workspace on them stops working when the owner's trial ends.
    """
    caps = fab.call("GET", f"{PBI_API}/capacities", kind="pbi")["value"]
    trials = [c for c in caps if c.get("state") == "Active" and str(c.get("sku", "")).upper().startswith("FT")]
    own = [c for c in trials if c.get("capacityUserAccessRight") == "Admin"]
    if not own:
        sys.exit(f"You don't have your own Fabric trial yet ({len(trials)} trials started by other people are "
                 "open to you, but they end when their owners' trials do). Start one: app.fabric.microsoft.com > "
                 "profile picture > Start trial > Activate. Then run this again.")
    log(f"Using your trial capacity {own[0]['displayName']!r} ({own[0].get('region')})")
    return own[0]


def workspace(fab, capacity):
    ws = next((w for w in fab.list("/workspaces") if w["displayName"] == WORKSPACE_NAME), None)
    if ws is None:
        ws = fab.call("POST", "/workspaces", body={"displayName": WORKSPACE_NAME,
                                                   "description": WORKSPACE_DESCRIPTION})
        log(f"Created workspace {WORKSPACE_NAME!r}")
    if ws.get("capacityId", "").lower() != capacity["id"].lower():
        fab.call("POST", f"/workspaces/{ws['id']}/assignToCapacity", body={"capacityId": capacity["id"]})
        log("Moved the workspace to your trial capacity")
    return ws["id"]


def find_item(fab, ws, item_type, name):
    return next((i for i in fab.list(f"/workspaces/{ws}/items?type={item_type}") if i["displayName"] == name), None)


def lakehouse(fab, ws):
    lh = find_item(fab, ws, "Lakehouse", LAKEHOUSE_NAME)
    if lh is None:
        lh = fab.call("POST", f"/workspaces/{ws}/lakehouses", body={
            "displayName": LAKEHOUSE_NAME, "description": "Docket star schema as Delta tables"})
        lh = lh if lh.get("id") else find_item(fab, ws, "Lakehouse", LAKEHOUSE_NAME)
        log("Created lakehouse")
    for _ in range(90):
        full = fab.call("GET", f"/workspaces/{ws}/lakehouses/{lh['id']}")
        sql = (full.get("properties") or {}).get("sqlEndpointProperties") or {}
        if sql.get("provisioningStatus") == "Success":
            return full
        time.sleep(10)
    raise RuntimeError("The lakehouse SQL endpoint did not finish provisioning")


def upload(fab, ws, lh, rel_path, src):
    """Write one local file to the lakehouse's Files area through the OneLake DFS API."""
    url = f"https://onelake.dfs.fabric.microsoft.com/{ws}/{lh}/Files/{quote(rel_path)}"
    fab.request("PUT", url + "?resource=file", kind="storage", headers=ONELAKE_VERSION, ok=(201,))
    pos = 0
    with open(src, "rb") as f:
        while chunk := f.read(32 << 20):
            fab.request("PATCH", f"{url}?action=append&position={pos}", kind="storage", data=chunk,
                        headers={**ONELAKE_VERSION, "Content-Type": "application/octet-stream"}, ok=(202,))
            pos += len(chunk)
    fab.request("PATCH", f"{url}?action=flush&position={pos}", kind="storage", data=b"",
                headers=ONELAKE_VERSION, ok=(200,))
    return pos


# ---------------------------------------------------------------- item definitions

def put_item(fab, ws, item_type, collection, name, description, definition):
    item = find_item(fab, ws, item_type, name)
    if item:
        fab.call("POST", f"/workspaces/{ws}/{collection}/{item['id']}/updateDefinition",
                 body={"definition": definition})
        log(f"Updated {item_type.lower()} {name!r}")
        return item["id"]
    created = fab.call("POST", f"/workspaces/{ws}/{collection}",
                       body={"displayName": name, "description": description, "definition": definition})
    log(f"Created {item_type.lower()} {name!r}")
    return created.get("id") or find_item(fab, ws, item_type, name)["id"]


def notebook_definition(ws, lh):
    import duckdb
    src = (ROOT / "fabric" / "build_lakehouse.py").read_text(encoding="utf-8")
    for key, value in {"WORKSPACE_ID": ws, "LAKEHOUSE_ID": lh, "LAKEHOUSE_NAME": LAKEHOUSE_NAME,
                       "MODEL_NAME": MODEL_NAME, "DUCKDB_VERSION": duckdb.__version__}.items():
        src = src.replace("{{" + key + "}}", value)
    return {"format": "fabricGitSource", "parts": [part("notebook-content.py", src.encode("utf-8"))]}


PARTITION = re.compile(r"(?ms)^\tpartition (?P<name>.+?) = m\n.*?(?=^\t\S|^\S|\Z)")


def direct_lake_table(text):
    """Swap a table's import partition (Parquet via Power Query) for a Direct Lake entity partition."""
    m = PARTITION.search(text)
    if m is None:
        raise ValueError("no import partition found")
    entity = re.search(r'DataFolder & "([^"]+)\.parquet"', m.group(0)).group(1)
    block = (f"\tpartition {m.group('name')} = entity\n"
             f"\t\tmode: directLake\n"
             f"\t\tsource\n"
             f"\t\t\tentityName: {entity}\n"
             f"\t\t\tschemaName: dbo\n"
             f"\t\t\texpressionSource: DatabaseQuery\n\n")
    text = text[:m.start()] + block + text[m.end():]
    return re.sub(r"(?m)^(\t\tsourceColumn: )(.+)$", lambda c: c.group(1) + snake(c.group(2)), text)


def model_definition(sql_server, sql_endpoint_id):
    base = PBI / "Docket.SemanticModel"
    expression = (
        "expression DatabaseQuery =\n"
        "\t\tlet\n"
        f'\t\t    database = Sql.Database("{sql_server}", "{sql_endpoint_id}")\n'
        "\t\tin\n"
        "\t\t    database\n"
        f"\tlineageTag: {uuid.uuid5(uuid.NAMESPACE_URL, 'docket/DatabaseQuery')}\n\n"
        "\tannotation PBI_IncludeFutureArtifacts = False\n")
    parts = [part("definition.pbism", (base / "definition.pbism").read_bytes())]
    for f in sorted((base / "definition").rglob("*.tmdl")):
        rel = f.relative_to(base).as_posix()
        text = f.read_text(encoding="utf-8")
        if rel == "definition/expressions.tmdl":
            text = expression
        elif rel.startswith("definition/tables/"):
            text = direct_lake_table(text)
        elif rel == "definition/model.tmdl":
            text = re.sub(r"(?m)^annotation PBI_QueryOrder = .*\n\n?", "", text)
        parts.append(part(rel, text.encode("utf-8")))
    return {"format": "TMDL", "parts": parts}


def report_definition(model_id):
    base = PBI / "Docket.Report"
    pbir = json.loads((base / "definition.pbir").read_text(encoding="utf-8"))
    pbir["datasetReference"] = {"byConnection": {"connectionString": f"semanticmodelid={model_id}"}}
    parts = [part("definition.pbir", json.dumps(pbir, indent=2).encode("utf-8"))]
    for f in sorted(p for p in base.rglob("*") if p.is_file()):
        rel = f.relative_to(base).as_posix()
        if rel in ("definition.pbir", ".platform") or rel.startswith(".pbi/"):
            continue
        parts.append(part(rel, f.read_bytes()))
    return {"format": "PBIR", "parts": parts}


# ---------------------------------------------------------------- jobs, refresh, checks

def run_notebook(fab, ws, nb):
    try:
        r = fab.request("POST", f"/workspaces/{ws}/items/{nb}/jobs/instances?jobType=RunNotebook", ok=(202,))
    except RuntimeError as e:
        log(f"  query-string form refused ({str(e)[:200]}); trying the path form")
        r = fab.request("POST", f"/workspaces/{ws}/items/{nb}/jobs/RunNotebook/instances", ok=(202,))
    location = r.headers["Location"]
    log("Notebook run started (download, build and Delta tables: about 10 to 20 minutes)")
    t0 = time.time()
    last = None
    while True:
        time.sleep(30)
        job = fab.call("GET", location)
        status = job.get("status")
        if status != last:
            log(f"  {int(time.time() - t0)}s: {status}")
            last = status
        if status == "Completed":
            return
        if status in ("Failed", "Cancelled", "Deduped"):
            raise RuntimeError(f"Notebook run {status}: {json.dumps(job.get('failureReason'))[:2000]}")


def sync_sql_endpoint(fab, ws, sql_id):
    for path in (f"/workspaces/{ws}/sqlEndpoints/{sql_id}/refreshMetadata?preview=true",
                 f"/workspaces/{ws}/sqlEndpoints/{sql_id}/refreshMetadata"):
        try:
            fab.call("POST", path, body={})
            log("SQL endpoint metadata synced")
            return
        except RuntimeError as e:
            err = str(e)[:300]
    log(f"SQL endpoint sync API unavailable ({err}); waiting 90s for the automatic sync")
    time.sleep(90)


def refresh_model(fab, ws, model_id):
    base = f"{PBI_API}/groups/{ws}/datasets/{model_id}/refreshes"
    fab.request("POST", base, kind="pbi", body={"notifyOption": "NoNotification"}, ok=(202,))
    while True:
        time.sleep(10)
        latest = fab.call("GET", base + "?$top=1", kind="pbi")["value"][0]
        if latest["status"] == "Completed":
            log("Semantic model framed on the new tables")
            return
        if latest["status"] in ("Failed", "Disabled", "Cancelled"):
            raise RuntimeError(f"Semantic model refresh failed: {json.dumps(latest)[:2000]}")


def check_numbers(fab, ws, model_id):
    """Compare headline measures in Fabric with the web export built on the laptop."""
    query = ('EVALUATE ROW("Extract date", MAX(\'Build Info\'[Extract Date]), '
             '"Filed", [New Cases Filed], "Disposed", [Cases Disposed], "Clearance", [Clearance Rate], '
             '"Pending", [Pending Cases], "Median days", [Median Days to Disposition], '
             '"Records checked", [Records Checked], "Records with issues", [Records With Issues])')
    res = fab.call("POST", f"{PBI_API}/groups/{ws}/datasets/{model_id}/executeQueries", kind="pbi",
                   body={"queries": [{"query": query}], "serializerSettings": {"includeNulls": True}})
    row = {k.strip("[]"): v for k, v in res["results"][0]["tables"][0]["rows"][0].items()}
    local = json.loads((ROOT / "web" / "data" / "fy-all-all.json").read_text(encoding="utf-8"))["kpi"]
    log("Fabric numbers, all fiscal years:")
    for k, v in row.items():
        log(f"  {k}: {v}")
    log(f"Laptop build (web/data): {json.dumps(local)}")
    return row


def schedule_weekly(fab, ws, nb):
    base = f"/workspaces/{ws}/items/{nb}/jobs/RunNotebook/schedules"
    if fab.call("GET", base).get("value"):
        log("Weekly schedule already exists")
        return
    start = dt.datetime.now().replace(second=0, microsecond=0)
    fab.call("POST", base, body={"enabled": True, "configuration": {
        "type": "Weekly", "startDateTime": start.isoformat(),
        "endDateTime": (start + dt.timedelta(days=60)).isoformat(),
        "localTimeZoneId": "Central Standard Time", "times": ["06:00"], "weekdays": ["Monday"]}})
    log("Scheduled the notebook for Mondays at 6:00 AM Central")


# ---------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-run", action="store_true", help="don't run the notebook")
    ap.add_argument("--upload-raw", action="store_true", help="copy data/raw to Files/docket/raw")
    ap.add_argument("--no-schedule", action="store_true", help="don't create the weekly schedule")
    args = ap.parse_args()

    fab = Fabric()
    capacity = trial_capacity(fab)
    ws = workspace(fab, capacity)
    lh_full = lakehouse(fab, ws)
    lh = lh_full["id"]
    sql = lh_full["properties"]["sqlEndpointProperties"]
    log(f"Lakehouse ready; SQL endpoint {sql['connectionString']}")

    for script in ("01_download.py", "02_build_model.py"):
        upload(fab, ws, lh, f"docket/pipeline/{script}", ROOT / "pipeline" / script)
    log("Uploaded the pipeline scripts to Files/docket/pipeline")
    if args.upload_raw:
        for f in sorted((ROOT / "data" / "raw").iterdir()):
            size = upload(fab, ws, lh, f"docket/raw/{f.name}", f)
            log(f"  uploaded {f.name} ({size / 1e6:,.0f} MB)")

    nb = put_item(fab, ws, "Notebook", "notebooks", NOTEBOOK_NAME,
                  "Downloads the clerk's extract, builds the star schema and writes Delta tables",
                  notebook_definition(ws, lh))
    if not args.skip_run:
        run_notebook(fab, ws, nb)
        sync_sql_endpoint(fab, ws, sql["id"])

    model = put_item(fab, ws, "SemanticModel", "semanticModels", MODEL_NAME,
                     "Direct Lake model over the docket lakehouse; 25 DAX measures",
                     model_definition(sql["connectionString"], sql["id"]))
    refresh_model(fab, ws, model)
    report = put_item(fab, ws, "Report", "reports", REPORT_NAME,
                      "Harris County criminal courts: 7 pages", report_definition(model))
    if not args.no_schedule:
        schedule_weekly(fab, ws, nb)
    check_numbers(fab, ws, model)

    log("\nDone:")
    log(f"  Workspace  https://app.fabric.microsoft.com/groups/{ws}")
    log(f"  Report     https://app.fabric.microsoft.com/groups/{ws}/reports/{report}")
    log(f"  Lakehouse  https://app.fabric.microsoft.com/groups/{ws}/lakehouses/{lh}")
    log(f"  Notebook   https://app.fabric.microsoft.com/groups/{ws}/synapsenotebooks/{nb}")


if __name__ == "__main__":
    main()
