#!/usr/bin/env python3
# benchmark.py — times all 8 queries against both databases and writes
# results/raw_timings.csv, plus EXPLAIN evidence for Q1/Q5/Q8 and an
# environment snapshot.
#
# Isolation: PostgreSQL is benchmarked fully while the ClickHouse container
# is stopped, then the reverse -- so neither engine's numbers are diluted by
# the other competing for the host's CPU/memory/disk at the same time. This
# means this script itself controls the containers (docker compose
# stop/start), not just connects to them.
#
# Cold vs warm: "cold" = the query's first execution this run (pays for
# parsing/planning and any disk reads not already in a buffer/page cache);
# "warm" = the next 5 executions of the *same* query, back to back. This
# script does NOT reset caches between different queries -- only within a
# query's own cold-then-5-warm sequence does "cold" mean anything -- which
# is the standard, practical reading of PLAN.md's requirement.
import csv
import glob
import os
import platform
import re
import shutil
import subprocess
import time
import uuid
from datetime import datetime

import clickhouse_connect
import psycopg2

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
QUERIES_DIR = os.path.join(REPO_ROOT, "sql", "queries")
EXPLAINS_DIR = os.path.join(REPO_ROOT, "results", "explains")
RAW_TIMINGS_PATH = os.path.join(REPO_ROOT, "results", "raw_timings.csv")
ENVIRONMENT_PATH = os.path.join(REPO_ROOT, "results", "environment.txt")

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

# Pinned image tags from docker-compose.yml -- kept here too so
# environment.txt can record the exact digests actually benchmarked.
IMAGES = ["postgres:18.4", "clickhouse/clickhouse-server:26.6.1.1193"]

WARM_RUNS = 5
EXPLAIN_QUERY_IDS = [1, 5, 8]


# -----------------------------------------------------------------------
# query catalog helpers
# -----------------------------------------------------------------------
def discover_query_ids():
    pg_files = sorted(glob.glob(os.path.join(QUERIES_DIR, "q*_pg.sql")))
    ids = [int(m.group(1)) for p in pg_files if (m := re.match(r"q(\d+)_pg\.sql$", os.path.basename(p)))]
    return sorted(ids)


def load_query_sql(qid, dialect):
    path = os.path.join(QUERIES_DIR, f"q{qid}_{dialect}.sql")
    with open(path) as f:
        # Trailing ';' trips up ClickHouse's HTTP query endpoint (rejects it
        # as a second, empty statement); harmless to strip for Postgres too.
        return f.read().strip().rstrip(";")


# -----------------------------------------------------------------------
# docker compose control (for the stop-one-DB-while-benchmarking-the-other
# isolation policy)
# -----------------------------------------------------------------------
def compose_stop(service):
    print(f"  stopping {service} container...")
    subprocess.run(["docker", "compose", "stop", service], cwd=REPO_ROOT, check=True,
                    capture_output=True, text=True)


def wait_for_healthy(container_name, timeout=120):
    print(f"  waiting for {container_name} to become healthy...")
    deadline = time.time() + timeout
    while time.time() < deadline:
        result = subprocess.run(
            ["docker", "inspect", "-f", "{{.State.Health.Status}}", container_name],
            capture_output=True, text=True,
        )
        if result.stdout.strip() == "healthy":
            return
        time.sleep(2)
    raise RuntimeError(f"{container_name} did not become healthy within {timeout}s")


def compose_start(service):
    print(f"  starting {service} container...")
    subprocess.run(["docker", "compose", "start", service], cwd=REPO_ROOT, check=True,
                    capture_output=True, text=True)
    wait_for_healthy(f"bench_{service}")


def connect_with_retry(connect_fn, attempts=5, delay=2):
    last_err = None
    for _ in range(attempts):
        try:
            return connect_fn()
        except Exception as e:  # noqa: BLE001 -- broad on purpose, just retrying a fresh connection
            last_err = e
            time.sleep(delay)
    raise last_err


# -----------------------------------------------------------------------
# timed query execution -- same method (client-side wall clock around
# execute + full fetch) for both engines, so the numbers are comparable
# -----------------------------------------------------------------------
def pg_run(cur, sql):
    cur.execute(sql)
    return len(cur.fetchall())


def ch_run(client, sql):
    return len(client.query(sql).result_rows)


def time_once(run_fn):
    t0 = time.perf_counter()
    rows_returned = run_fn()
    elapsed = time.perf_counter() - t0
    return elapsed, rows_returned


def benchmark_db(db_name, query_ids, run_fn_factory, csv_writer, csv_file):
    for qid in query_ids:
        sql = load_query_sql(qid, "pg" if db_name == "postgres" else "ch")
        run_fn = run_fn_factory(sql)

        elapsed, rows = time_once(run_fn)
        write_timing_row(csv_writer, csv_file, db_name, qid, "cold", 0, elapsed, rows)
        print(f"  {db_name} q{qid} cold:    {elapsed:.4f}s ({rows} rows)")

        for i in range(1, WARM_RUNS + 1):
            elapsed, rows = time_once(run_fn)
            write_timing_row(csv_writer, csv_file, db_name, qid, "warm", i, elapsed, rows)
            print(f"  {db_name} q{qid} warm[{i}]: {elapsed:.4f}s ({rows} rows)")


def write_timing_row(writer, f, db, qid, run_type, run_index, elapsed, rows):
    writer.writerow([db, f"q{qid}", run_type, run_index, f"{elapsed:.6f}", rows, datetime.now().isoformat()])
    f.flush()  # each run is cheap to lose without this if the script dies mid-benchmark


# -----------------------------------------------------------------------
# EXPLAIN evidence for Q1, Q5, Q8 (Phase 6 report references these)
# -----------------------------------------------------------------------
def capture_postgres_explains(cur, query_ids):
    for qid in query_ids:
        sql = load_query_sql(qid, "pg")
        cur.execute(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT) {sql}")
        plan_text = "\n".join(row[0] for row in cur.fetchall())
        path = os.path.join(EXPLAINS_DIR, f"q{qid}_postgres_explain.txt")
        with open(path, "w") as f:
            f.write(plan_text + "\n")
        print(f"  wrote {path}")


def capture_clickhouse_explains(client, query_ids):
    for qid in query_ids:
        sql = load_query_sql(qid, "ch")

        plan_text = "\n".join(row[0] for row in client.query(f"EXPLAIN {sql}").result_rows)

        # Run the query for real, tagged with a query_id, so we can pull its
        # stats back out of system.query_log (read_rows/bytes, memory, time).
        query_id = f"explain_q{qid}_{uuid.uuid4().hex[:8]}"
        client.query(sql, settings={"query_id": query_id})
        client.command("SYSTEM FLUSH LOGS")  # query_log flush is async by default; force it
        stats_rows = client.query(
            "SELECT read_rows, read_bytes, memory_usage, query_duration_ms "
            "FROM system.query_log "
            f"WHERE query_id = '{query_id}' AND type = 'QueryFinish' "
            "ORDER BY event_time_microseconds DESC LIMIT 1"
        ).result_rows

        path = os.path.join(EXPLAINS_DIR, f"q{qid}_clickhouse_explain.txt")
        with open(path, "w") as f:
            f.write("EXPLAIN plan:\n")
            f.write(plan_text + "\n\n")
            f.write("system.query_log (read_rows, read_bytes, memory_usage, query_duration_ms):\n")
            f.write(str(stats_rows[0]) if stats_rows else "(no query_log entry found)")
            f.write("\n")
        print(f"  wrote {path}")


# -----------------------------------------------------------------------
# environment snapshot
# -----------------------------------------------------------------------
def shell_out(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.strip()
    except Exception:  # noqa: BLE001 -- best-effort, this is descriptive metadata only
        return "unknown"


def cpu_brand():
    if platform.system() == "Darwin":
        return shell_out(["sysctl", "-n", "machdep.cpu.brand_string"])
    if platform.system() == "Linux":
        try:
            with open("/proc/cpuinfo") as f:
                for line in f:
                    if line.startswith("model name"):
                        return line.split(":", 1)[1].strip()
        except OSError:
            pass
    return "unknown"


def ram_total():
    if platform.system() == "Darwin":
        raw = shell_out(["sysctl", "-n", "hw.memsize"])
        return f"{int(raw) / 1e9:.1f} GB" if raw.isdigit() else "unknown"
    if platform.system() == "Linux":
        try:
            with open("/proc/meminfo") as f:
                for line in f:
                    if line.startswith("MemTotal"):
                        kb = int(line.split(":", 1)[1].strip().split()[0])
                        return f"{kb / 1e6:.1f} GB"
        except OSError:
            pass
    return "unknown"


def disk_type():
    # Best-effort: covers this project's dev machine (macOS) and the common
    # Linux case; anything else reports "unknown" rather than guessing.
    if platform.system() == "Darwin":
        out = shell_out(["diskutil", "info", "/"])
        for line in out.splitlines():
            if "Solid State" in line:
                return "SSD" if "Yes" in line else "HDD"
        return "unknown"
    if platform.system() == "Linux":
        out = shell_out(["lsblk", "-dn", "-o", "ROTA"])
        first_line = out.splitlines()[0].strip() if out and out != "unknown" else ""
        if first_line == "0":
            return "SSD"
        if first_line == "1":
            return "HDD"
        return "unknown"
    return "unknown"


def write_environment_info():
    lines = [
        f"generated_at: {datetime.now().isoformat()}",
        f"os: {platform.platform()}",
        f"machine: {platform.machine()}",
        f"python: {platform.python_version()}",
        f"cpu_count: {os.cpu_count()}",
        f"cpu_brand: {cpu_brand()}",
        f"ram_total: {ram_total()}",
        f"disk_type: {disk_type()}",
    ]
    disk = shutil.disk_usage(REPO_ROOT)
    lines.append(f"disk_total: {disk.total / 1e9:.1f} GB")
    lines.append(f"disk_free: {disk.free / 1e9:.1f} GB")
    lines.append(f"docker_version: {shell_out(['docker', '--version'])}")
    for image in IMAGES:
        digest = shell_out(["docker", "image", "inspect", image, "--format", "{{index .RepoDigests 0}}"])
        lines.append(f"image_digest[{image}]: {digest}")

    with open(ENVIRONMENT_PATH, "w") as f:
        f.write("\n".join(lines) + "\n")
    print(f"wrote {ENVIRONMENT_PATH}")


# -----------------------------------------------------------------------
def main():
    os.makedirs(EXPLAINS_DIR, exist_ok=True)
    write_environment_info()

    query_ids = discover_query_ids()

    with open(RAW_TIMINGS_PATH, "w", newline="") as csv_file:
        writer = csv.writer(csv_file)
        writer.writerow(["db", "query", "run_type", "run_index", "seconds", "rows_returned", "timestamp"])

        # ---- PostgreSQL, ClickHouse stopped ----
        print("=== Benchmarking PostgreSQL (ClickHouse stopped) ===")
        compose_stop("clickhouse")
        pg_conn = connect_with_retry(lambda: psycopg2.connect(**PG_DSN))
        pg_cur = pg_conn.cursor()
        benchmark_db("postgres", query_ids, lambda sql: (lambda: pg_run(pg_cur, sql)), writer, csv_file)
        print("  capturing EXPLAIN evidence for q1, q5, q8...")
        capture_postgres_explains(pg_cur, EXPLAIN_QUERY_IDS)
        pg_cur.close()
        pg_conn.close()

        # ---- ClickHouse, PostgreSQL stopped ----
        print("=== Benchmarking ClickHouse (PostgreSQL stopped) ===")
        compose_start("clickhouse")
        compose_stop("postgres")
        ch_client = connect_with_retry(lambda: clickhouse_connect.get_client(**CH_CONF))
        benchmark_db("clickhouse", query_ids, lambda sql: (lambda: ch_run(ch_client, sql)), writer, csv_file)
        print("  capturing EXPLAIN evidence for q1, q5, q8...")
        capture_clickhouse_explains(ch_client, EXPLAIN_QUERY_IDS)
        ch_client.close()

        # Leave both containers running, matching the state every other
        # Makefile target expects (`up`'s postcondition).
        compose_start("postgres")

    print(f"\ndone -- wrote {RAW_TIMINGS_PATH}")


if __name__ == "__main__":
    main()
