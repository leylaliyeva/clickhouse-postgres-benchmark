#!/usr/bin/env python3
# load_postgres.py — loads the CSVs from data/ into PostgreSQL via COPY,
# then creates the post-load indexes and ANALYZEs, timing every step.
#
# Table-creation and index-creation SQL both live in sql/postgres_ddl.sql
# (single source of truth) rather than being duplicated here; this script
# just splits that file into the two groups of statements so the CSV load
# doesn't pay for index maintenance row-by-row (see the design-choices
# comment at the top of postgres_ddl.sql).
import csv
import os
import time

import psycopg2

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(REPO_ROOT, "data")
DDL_PATH = os.path.join(REPO_ROOT, "sql", "postgres_ddl.sql")
RESULTS_PATH = os.path.join(REPO_ROOT, "results", "load_times.csv")

PG_DSN = dict(
    host=os.environ.get("PGHOST", "localhost"),
    port=int(os.environ.get("PGPORT", "5432")),
    dbname=os.environ.get("PGDATABASE", "bench"),
    user=os.environ.get("PGUSER", "bench"),
    password=os.environ.get("PGPASSWORD", "bench"),
)

# Dimensions before the fact table -- documents the intended load order even
# though there's no FK constraint enforcing it (see postgres_ddl.sql).
TABLES = ["dim_airline", "dim_aircraft", "dim_airport", "dim_date", "fact_flights"]


def split_ddl_statements(path):
    """Return (create_table_statements, create_index_statements) from the DDL
    file. Standalone '--' comment lines are dropped first so classification
    by leading keyword is unambiguous -- some of those comments mention
    'CREATE INDEX' in prose, which would otherwise confuse a naive substring
    search."""
    with open(path) as f:
        lines = f.readlines()
    code_lines = [ln for ln in lines if not ln.strip().startswith("--")]
    statements = [s.strip() for s in "".join(code_lines).split(";")]
    statements = [s for s in statements if s]
    tables = [s for s in statements if s.upper().startswith("CREATE TABLE")]
    indexes = [s for s in statements if s.upper().startswith("CREATE INDEX")]
    return tables, indexes


def main():
    table_stmts, index_stmts = split_ddl_statements(DDL_PATH)
    assert len(table_stmts) == 5, f"expected 5 CREATE TABLE statements, found {len(table_stmts)}"
    assert len(index_stmts) == 5, f"expected 5 CREATE INDEX statements, found {len(index_stmts)}"

    conn = psycopg2.connect(**PG_DSN)
    conn.autocommit = True
    cur = conn.cursor()

    # Drop + recreate so `make load` is safe to re-run on an already-loaded DB.
    for table in reversed(TABLES):
        cur.execute(f"DROP TABLE IF EXISTS {table} CASCADE")
    for stmt in table_stmts:
        cur.execute(stmt)

    timings = []
    for table in TABLES:
        csv_path = os.path.join(DATA_DIR, f"{table}.csv")
        t0 = time.time()
        with open(csv_path) as f:
            # NULL '' matches generate_data.py's convention: an empty CSV
            # field means NULL (only dim_airline.alliance uses this).
            cur.copy_expert(f"COPY {table} FROM STDIN WITH (FORMAT csv, HEADER true, NULL '')", f)
        elapsed = time.time() - t0
        row_count = cur.rowcount
        timings.append(("postgres", table, "copy", elapsed, row_count))
        print(f"  loaded {table}: {row_count:,} rows in {elapsed:.2f}s")

    print("creating post-load indexes...")
    t0 = time.time()
    for stmt in index_stmts:
        cur.execute(stmt)
    elapsed = time.time() - t0
    timings.append(("postgres", "fact_flights", "create_indexes", elapsed, None))
    print(f"  indexes created in {elapsed:.2f}s")

    print("running ANALYZE...")
    t0 = time.time()
    cur.execute("ANALYZE")
    elapsed = time.time() - t0
    timings.append(("postgres", "all_tables", "analyze", elapsed, None))
    print(f"  ANALYZE done in {elapsed:.2f}s")

    cur.close()
    conn.close()
    write_timings(timings)


def write_timings(timings):
    os.makedirs(os.path.dirname(RESULTS_PATH), exist_ok=True)
    file_exists = os.path.exists(RESULTS_PATH)
    with open(RESULTS_PATH, "a", newline="") as f:
        w = csv.writer(f)
        if not file_exists:
            w.writerow(["db", "table", "step", "seconds", "rows"])
        for db, table, step, elapsed, rows in timings:
            w.writerow([db, table, step, f"{elapsed:.4f}", rows if rows is not None else ""])


if __name__ == "__main__":
    main()
