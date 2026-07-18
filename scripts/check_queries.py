#!/usr/bin/env python3
# check_queries.py — Phase 4 correctness gate: every sql/queries/qN_pg.sql /
# qN_ch.sql pair must return the same result set from its own database.
#
# "Same result set" here means: same row count, and the same rows once
# canonicalized (sorted, so ORDER BY NULL-placement differences between the
# two engines can't cause a false mismatch; floats rounded to a fixed
# precision, so summation-order differences between a row store and a
# column store can't either). Canonicalized rows are then hashed so two
# 10,000+ row results can be compared cheaply.
#
# Writes a human-readable report to results/correctness.txt and exits
# nonzero if any pair disagrees -- this is what `make load && make validate`
# style verification relies on for Phase 4.
import glob
import hashlib
import os
import re
import sys
from decimal import Decimal

import clickhouse_connect
import psycopg2

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
QUERIES_DIR = os.path.join(REPO_ROOT, "sql", "queries")
RESULTS_PATH = os.path.join(REPO_ROOT, "results", "correctness.txt")

PG_DSN = dict(
    host=os.environ.get("PGHOST", "localhost"),
    port=int(os.environ.get("PGPORT", "5432")),
    dbname=os.environ.get("PGDATABASE", "bench"),
    user=os.environ.get("PGUSER", "bench"),
    password=os.environ.get("PGPASSWORD", "bench"),
)
CH_CONF = dict(
    host=os.environ.get("CLICKHOUSE_HOST", "localhost"),
    port=int(os.environ.get("CLICKHOUSE_PORT", "8123")),
    username=os.environ.get("CLICKHOUSE_USER", "bench"),
    password=os.environ.get("CLICKHOUSE_PASSWORD", "bench"),
    database=os.environ.get("CLICKHOUSE_DATABASE", "bench"),
)

FLOAT_ROUND_DECIMALS = 6


def canonical_value(v):
    # int/float/Decimal must all format identically (e.g. Postgres' SUM()
    # OVER on a bigint returns Decimal('65145.0'), ClickHouse's sum() on the
    # same logical value returns a plain int 65145 -- same number, different
    # Python type, so without normalizing they'd stringify differently and
    # cause a false-positive mismatch). bool is checked first since it's a
    # subclass of int in Python.
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, (int, float, Decimal)):
        return f"{round(float(v), FLOAT_ROUND_DECIMALS):.{FLOAT_ROUND_DECIMALS}f}"
    return str(v)


def canonicalize_rows(rows):
    canon = [tuple(canonical_value(v) for v in row) for row in rows]
    canon.sort()
    return canon


def checksum(canon_rows):
    h = hashlib.sha256()
    for row in canon_rows:
        h.update("|".join(row).encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()


def discover_query_ids():
    pg_files = sorted(glob.glob(os.path.join(QUERIES_DIR, "q*_pg.sql")))
    ids = []
    for path in pg_files:
        m = re.match(r"q(\d+)_pg\.sql$", os.path.basename(path))
        if m:
            ids.append(int(m.group(1)))
    return sorted(ids)


def main():
    pg_conn = psycopg2.connect(**PG_DSN)
    pg_cur = pg_conn.cursor()
    ch_client = clickhouse_connect.get_client(**CH_CONF)

    query_ids = discover_query_ids()
    lines = []
    all_ok = True

    for qid in query_ids:
        pg_path = os.path.join(QUERIES_DIR, f"q{qid}_pg.sql")
        ch_path = os.path.join(QUERIES_DIR, f"q{qid}_ch.sql")
        with open(pg_path) as f:
            pg_sql = f.read()
        with open(ch_path) as f:
            # ClickHouse's HTTP query endpoint rejects a trailing ';' as an
            # (empty) second statement -- psycopg2 doesn't care either way.
            ch_sql = f.read().strip().rstrip(";")

        pg_cur.execute(pg_sql)
        pg_rows = pg_cur.fetchall()
        ch_rows = ch_client.query(ch_sql).result_rows

        pg_canon = canonicalize_rows(pg_rows)
        ch_canon = canonicalize_rows(ch_rows)
        pg_count, ch_count = len(pg_canon), len(ch_canon)
        pg_hash, ch_hash = checksum(pg_canon), checksum(ch_canon)

        ok = pg_count == ch_count and pg_hash == ch_hash
        all_ok = all_ok and ok

        status = "OK" if ok else "MISMATCH"
        line = (f"Q{qid}: postgres_rows={pg_count} clickhouse_rows={ch_count} "
                f"postgres_sha256={pg_hash[:16]} clickhouse_sha256={ch_hash[:16]} [{status}]")
        print(line)
        lines.append(line)

        if not ok:
            only_pg = [r for r in pg_canon if r not in ch_canon][:3]
            only_ch = [r for r in ch_canon if r not in pg_canon][:3]
            for r in only_pg:
                lines.append(f"  only in postgres:   {r}")
            for r in only_ch:
                lines.append(f"  only in clickhouse: {r}")

    pg_cur.close()
    pg_conn.close()
    ch_client.close()

    os.makedirs(os.path.dirname(RESULTS_PATH), exist_ok=True)
    with open(RESULTS_PATH, "w") as f:
        f.write("\n".join(lines) + "\n")

    print()
    if not all_ok:
        print(f"Correctness check FAILED -- see {RESULTS_PATH}", file=sys.stderr)
        sys.exit(1)
    print(f"Correctness check PASSED -- all {len(query_ids)} query pairs agree. See {RESULTS_PATH}")


if __name__ == "__main__":
    main()
