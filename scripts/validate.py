#!/usr/bin/env python3
# validate.py — proves the same data landed in both databases after Phase 3
# loading. Compares row counts for every table (catches truncated loads,
# off-by-one CSVs, etc.), plus a handful of aggregate checksums on
# fact_flights specifically -- SUM/MIN/MAX/COUNT DISTINCT are far more
# likely than a bare row count to reveal a subtle bug (wrong column order,
# bad NULL handling, silent type coercion).
#
# Exits nonzero and prints every mismatch if anything disagrees; Makefile's
# `validate` target relies on this exit code (`make load && make validate`).
import os
import sys

import clickhouse_connect
import psycopg2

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

TABLES = ["dim_airline", "dim_aircraft", "dim_airport", "dim_date", "fact_flights"]
FLOAT_RELATIVE_TOLERANCE = 1e-6

# (label, postgres SQL, clickhouse SQL, is_float)
# is_float=True -> compared with a relative tolerance (COPY/INSERT can
# introduce tiny floating-point rounding differences between engines);
# is_float=False -> compared for exact equality (counts, timestamps).
FACT_CHECKS = [
    ("SUM(passengers)", "SELECT SUM(passengers) FROM fact_flights", "SELECT sum(passengers) FROM fact_flights", True),
    ("SUM(distance_km)", "SELECT SUM(distance_km) FROM fact_flights", "SELECT sum(distance_km) FROM fact_flights", True),
    ("SUM(dep_delay_min)", "SELECT SUM(dep_delay_min) FROM fact_flights", "SELECT sum(dep_delay_min) FROM fact_flights", True),
    ("MIN(departure_ts)", "SELECT MIN(departure_ts) FROM fact_flights", "SELECT min(departure_ts) FROM fact_flights", False),
    ("MAX(departure_ts)", "SELECT MAX(departure_ts) FROM fact_flights", "SELECT max(departure_ts) FROM fact_flights", False),
    ("COUNT(DISTINCT aircraft_id)", "SELECT COUNT(DISTINCT aircraft_id) FROM fact_flights",
     # uniqExact (not the default HyperLogLog-based uniq()) gives an EXACT
     # cardinality, matching COUNT(DISTINCT ...) semantics precisely.
     "SELECT uniqExact(aircraft_id) FROM fact_flights", False),
]


def pg_scalar(cur, sql):
    cur.execute(sql)
    return cur.fetchone()[0]


def relative_diff(a, b):
    if a == b:
        return 0.0
    denom = max(abs(a), abs(b), 1e-12)
    return abs(a - b) / denom


def main():
    pg_conn = psycopg2.connect(**PG_DSN)
    pg_cur = pg_conn.cursor()
    ch_client = clickhouse_connect.get_client(**CH_CONF)

    mismatches = []

    print("=== row counts (all tables) ===")
    for table in TABLES:
        pg_count = pg_scalar(pg_cur, f"SELECT COUNT(*) FROM {table}")
        ch_count = ch_client.command(f"SELECT count() FROM {table}")
        ok = pg_count == ch_count
        print(f"  {table:<14s} postgres={pg_count:>10,}  clickhouse={ch_count:>10,}  [{'OK' if ok else 'MISMATCH'}]")
        if not ok:
            mismatches.append(f"{table}: row count postgres={pg_count} != clickhouse={ch_count}")

    print()
    print("=== fact_flights aggregate checks ===")
    for label, pg_sql, ch_sql, is_float in FACT_CHECKS:
        pg_val = pg_scalar(pg_cur, pg_sql)
        ch_val = ch_client.command(ch_sql)
        if is_float:
            pg_val, ch_val = float(pg_val), float(ch_val)
            diff = relative_diff(pg_val, ch_val)
            ok = diff <= FLOAT_RELATIVE_TOLERANCE
            print(f"  {label:<28s} postgres={pg_val!r:<22} clickhouse={ch_val!r:<22} rel_diff={diff:.2e}  [{'OK' if ok else 'MISMATCH'}]")
        else:
            # departure_ts comes back as datetime from both drivers; str()
            # on both sides sidesteps any driver-specific type mismatch.
            ok = str(pg_val) == str(ch_val)
            print(f"  {label:<28s} postgres={pg_val!r:<22} clickhouse={ch_val!r:<22} [{'OK' if ok else 'MISMATCH'}]")
        if not ok:
            mismatches.append(f"{label}: postgres={pg_val} != clickhouse={ch_val}")

    pg_cur.close()
    pg_conn.close()
    ch_client.close()

    print()
    if mismatches:
        print(f"VALIDATION FAILED -- {len(mismatches)} mismatch(es):")
        for m in mismatches:
            print(f"  - {m}")
        sys.exit(1)

    print("VALIDATION PASSED -- postgres and clickhouse agree on all checks.")


if __name__ == "__main__":
    main()
