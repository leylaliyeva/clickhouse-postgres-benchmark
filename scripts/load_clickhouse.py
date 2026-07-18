#!/usr/bin/env python3
# load_clickhouse.py — loads the CSVs from data/ into ClickHouse using
# clickhouse-connect's raw_insert, which streams the open file handle
# straight into the HTTP request body (no shelling out to the
# clickhouse-client CLI, no giant string built in memory).
#
# No special post-load step beyond the insert itself (see PLAN.md Phase 3):
# ClickHouse's background merges settle on their own, and deliberately
# adding e.g. an OPTIMIZE here would break the symmetric-in-spirit tuning
# policy (Postgres gets indexes+ANALYZE, ClickHouse gets nothing extra --
# both disclosed in REPORT.md).
import csv
import os
import time

import clickhouse_connect

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(REPO_ROOT, "data")
DDL_PATH = os.path.join(REPO_ROOT, "sql", "clickhouse_ddl.sql")
RESULTS_PATH = os.path.join(REPO_ROOT, "results", "load_times.csv")

CH_CONF = dict(
    host=os.environ.get("CLICKHOUSE_HOST", "localhost"),
    port=int(os.environ.get("CLICKHOUSE_PORT", "8123")),
    username=os.environ.get("CLICKHOUSE_USER", "bench"),
    password=os.environ.get("CLICKHOUSE_PASSWORD", "bench"),
    database=os.environ.get("CLICKHOUSE_DATABASE", "bench"),
)

TABLES = ["dim_airline", "dim_aircraft", "dim_airport", "dim_date", "fact_flights"]

# Matches load_postgres.py's `COPY ... NULL ''`: an empty CSV field means
# NULL, not the empty string, for the one Nullable column (dim_airline.alliance).
# ClickHouse's CSV default is the literal text "\N" for NULL, so this must be
# set explicitly or the two DBs would disagree on ~30% of dim_airline.alliance.
NULL_REPRESENTATION_SETTINGS = {"format_csv_null_representation": ""}


def split_create_table_statements(path):
    with open(path) as f:
        lines = f.readlines()
    code_lines = [ln for ln in lines if not ln.strip().startswith("--")]
    statements = [s.strip() for s in "".join(code_lines).split(";")]
    return [s for s in statements if s]


def main():
    table_stmts = split_create_table_statements(DDL_PATH)
    assert len(table_stmts) == 5, f"expected 5 CREATE TABLE statements, found {len(table_stmts)}"

    client = clickhouse_connect.get_client(**CH_CONF)

    for table in reversed(TABLES):
        client.command(f"DROP TABLE IF EXISTS {table}")
    for stmt in table_stmts:
        client.command(stmt)

    timings = []
    for table in TABLES:
        csv_path = os.path.join(DATA_DIR, f"{table}.csv")
        t0 = time.time()
        with open(csv_path, "rb") as f:
            client.raw_insert(table, insert_block=f, fmt="CSVWithNames", settings=NULL_REPRESENTATION_SETTINGS)
        elapsed = time.time() - t0
        row_count = client.command(f"SELECT count() FROM {table}")
        timings.append(("clickhouse", table, "insert", elapsed, row_count))
        print(f"  loaded {table}: {row_count:,} rows in {elapsed:.2f}s")

    client.close()
    write_timings(timings)


def write_timings(timings):
    os.makedirs(os.path.dirname(RESULTS_PATH), exist_ok=True)
    file_exists = os.path.exists(RESULTS_PATH)
    with open(RESULTS_PATH, "a", newline="") as f:
        w = csv.writer(f)
        if not file_exists:
            w.writerow(["db", "table", "step", "seconds", "rows"])
        for db, table, step, elapsed, rows in timings:
            w.writerow([db, table, step, f"{elapsed:.4f}", rows])


if __name__ == "__main__":
    main()
