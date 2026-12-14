# Fabric notebook source

# METADATA ********************

# META {
# META   "kernel_info": {
# META     "name": "synapse_pyspark"
# META   },
# META   "dependencies": {
# META     "lakehouse": {
# META       "default_lakehouse": "{{LAKEHOUSE_ID}}",
# META       "default_lakehouse_name": "{{LAKEHOUSE_NAME}}",
# META       "default_lakehouse_workspace_id": "{{WORKSPACE_ID}}"
# META     }
# META   }
# META }

# MARKDOWN ********************

# # Docket: build the Lakehouse tables
#
# Runs the same pipeline as the laptop version, then saves the model as Delta tables for the Direct Lake semantic model.
#
# 1. Download the Harris County District Clerk's criminal extract (`pipeline/01_download.py`).
# 2. Clean it and build the star schema with DuckDB (`pipeline/02_build_model.py`). Names, birth dates, addresses and person IDs are dropped as the files are read.
# 3. Save each table as a Delta table in this Lakehouse, with snake_case column names.
# 4. Reframe the Docket semantic model so the report shows the new data.
#
# `pipeline/05_deploy_fabric.py` copies the scripts from the GitHub repo into `Files/docket/pipeline` and schedules this notebook weekly.

# CELL ********************

import json, os, re, runpy, shutil, subprocess, sys, time

WORKSPACE_ID = "{{WORKSPACE_ID}}"
LAKEHOUSE_ID = "{{LAKEHOUSE_ID}}"
ONELAKE = f"abfss://{WORKSPACE_ID}@onelake.dfs.fabric.microsoft.com/{LAKEHOUSE_ID}"
WORK = "/tmp/docket"

subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet", "duckdb=={{DUCKDB_VERSION}}", "openpyxl"])
shutil.rmtree(WORK, ignore_errors=True)
os.makedirs(f"{WORK}/pipeline")
os.makedirs(f"{WORK}/data/raw")
for f in notebookutils.fs.ls(f"{ONELAKE}/Files/docket/pipeline"):
    notebookutils.fs.cp(f.path, f"file:{WORK}/pipeline/{f.name}")
print(sorted(os.listdir(f"{WORK}/pipeline")))


def run_script(name, *args):
    """Run a pipeline script as if from the command line, from WORK/pipeline."""
    sys.argv = [name, *args]
    try:
        runpy.run_path(f"{WORK}/pipeline/{name}", run_name="__main__")
    except SystemExit as e:
        if e.code not in (None, 0):
            raise RuntimeError(f"{name} exited with {e.code}") from e

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }

# MARKDOWN ********************

# ## 1. Download the extract
#
# If the clerk's site can't be reached from Fabric, the notebook uses the copy in `Files/docket/raw` instead.

# CELL ********************

t0 = time.time()
try:
    run_script("01_download.py")
    source = "Downloaded from the District Clerk"
except Exception as e:
    print(f"Download failed ({e}); using the copy in Files/docket/raw")
    shutil.rmtree(f"{WORK}/data/raw", ignore_errors=True)
    os.makedirs(f"{WORK}/data/raw")
    for f in notebookutils.fs.ls(f"{ONELAKE}/Files/docket/raw"):
        notebookutils.fs.cp(f.path, f"file:{WORK}/data/raw/{f.name}")
    source = "Copied from Files/docket/raw"
print(f"{source} in {time.time() - t0:.0f}s:")
for name in sorted(os.listdir(f"{WORK}/data/raw")):
    print(f"  {name}  {os.path.getsize(f'{WORK}/data/raw/{name}') / 1e6:,.1f} MB")

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }

# MARKDOWN ********************

# ## 2. Clean the data and build the star schema

# CELL ********************

t0 = time.time()
run_script("02_build_model.py")
print(f"Model built in {time.time() - t0:.0f}s")
print(open(f"{WORK}/data/model/build_summary.json").read())

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }

# MARKDOWN ********************

# ## 3. Save the tables as Delta tables
#
# Delta column names can't contain spaces, so each column gets a snake_case name. The semantic model maps them back to the names the report uses.

# CELL ********************

def snake(name):
    return re.sub(r"[^0-9a-z]+", "_", name.lower()).strip("_")


model_dir = f"{WORK}/data/model"
archive = f"{ONELAKE}/Files/docket/model"
try:
    notebookutils.fs.rm(archive, True)
except Exception:
    pass

counts = {}
for name in sorted(os.listdir(model_dir)):
    notebookutils.fs.cp(f"file:{model_dir}/{name}", f"{archive}/{name}")
    if not name.endswith(".parquet"):
        continue
    table = name[: -len(".parquet")]
    df = spark.read.parquet(f"{archive}/{name}")
    df = df.toDF(*[snake(c) for c in df.columns])
    (df.write.mode("overwrite").option("overwriteSchema", "true")
       .format("delta").save(f"{ONELAKE}/Tables/{table}"))
    counts[table] = spark.read.format("delta").load(f"{ONELAKE}/Tables/{table}").count()
print(json.dumps(counts, indent=1))

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }

# MARKDOWN ********************

# ## 4. Reframe the semantic model
#
# Direct Lake reads the Delta tables directly, so a refresh only points the model at the new table versions. On the very first run the model doesn't exist yet, and this step is skipped.

# CELL ********************

time.sleep(30)
try:
    import sempy.fabric as fabric
    fabric.refresh_dataset(dataset="{{MODEL_NAME}}", workspace=WORKSPACE_ID)
    print("Semantic model refresh requested")
except Exception as e:
    print(f"Semantic model not refreshed: {e}")

# METADATA ********************

# META {
# META   "language": "python",
# META   "language_group": "synapse_pyspark"
# META }
