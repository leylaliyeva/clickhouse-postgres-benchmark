# PLAN.md — ClickHouse vs PostgreSQL Analytical Benchmark

> Instructions for Claude Code. Work through the phases **in order**. Complete and verify each phase before starting the next. After every phase, run the verification step listed and stop if it fails.

## Project goal

Build a fully reproducible benchmark comparing PostgreSQL and ClickHouse on identical 10M-row flight-operations star-schema data, with 8 self-designed analytical queries, sound methodology (warm-ups, 5+ repetitions, median), raw timing files, and a `REPORT.md`. Everything must run end-to-end with `make all` on a machine that has only Docker + Python installed.

## Ground rules (apply to every phase)

- Both databases run via Docker Compose with **pinned image tags** and **identical CPU/memory limits**.
- Data is generated **once** with a **fixed random seed**, written to CSV, and the **same files** are loaded into both DBs. Never generate per-database.
- Tuning policy: **Option B (reasonable, symmetric, disclosed)** — PostgreSQL gets indexes on FK columns + timestamp and tuned `shared_buffers`/`work_mem`; ClickHouse gets a deliberate `ORDER BY` key. Every tuning choice must be written down in `REPORT.md` under "Methodology".
- Raw timings are saved to `results/*.csv` — never only printed.
- `data/` is in `.gitignore`; `results/` from the final run is committed.
- Keep code simple and heavily commented — the author must be able to explain every line in a defense session.
- Python only (stdlib + `numpy`, `psycopg2-binary`, `clickhouse-connect`, `matplotlib`). Pin versions in `requirements.txt`.

## Repository layout (create in Phase 0)

```
.
├── docker-compose.yml
├── Makefile
├── requirements.txt
├── README.md
├── REPORT.md
├── .gitignore
├── sql/
│   ├── postgres_ddl.sql
│   ├── clickhouse_ddl.sql
│   └── queries/            # q1_pg.sql, q1_ch.sql, ... (dialect pairs)
├── scripts/
│   ├── generate_data.py
│   ├── load_postgres.py    # or psql COPY inside Makefile
│   ├── load_clickhouse.py
│   ├── validate.py
│   ├── benchmark.py
│   └── report.py
├── data/                   # gitignored, generated CSVs
└── results/                # raw timings + charts, committed
```

---

## Phase 0 — Scaffold

1. Create the directory layout above, `.gitignore` (`data/`, `__pycache__/`, `.venv/`), `requirements.txt`, empty `README.md` and `REPORT.md` stubs.
2. Write `docker-compose.yml`:
   - `postgres` service: pinned tag (e.g. `postgres:17.x`), env for db/user/password, volume for pgdata, healthcheck via `pg_isready`.
   - `clickhouse` service: pinned tag (e.g. `clickhouse/clickhouse-server:25.x`), healthcheck via HTTP ping on 8123.
   - Both: `cpus: 4`, `mem_limit: 8g` (adjust to host, but keep **identical**).
3. Write the `Makefile` with targets: `up`, `generate`, `load`, `validate`, `benchmark`, `report`, `down`, `clean`, `all` (runs everything in order). Targets that need the DBs must wait for healthchecks.

**Verify:** `make up` starts both containers healthy; `make down` tears them down.

## Phase 1 — Schema (flight operations star schema)

Domain: airline flight operations. 1 fact + 4 dimensions:

- `fact_flights` (~10,000,000 rows): `flight_id`, `airline_id`, `aircraft_id`, `origin_airport_id`, `date_id`, `departure_ts`, `passengers`, `distance_km`, `dep_delay_min`, `arr_delay_min`, `fuel_liters`
- `dim_airline` (~200): key + `airline_name`, `iata_code`, `country`, `alliance`, `carrier_type` (legacy/low-cost/regional/cargo)
- `dim_aircraft` (~5,000 individual airframes): key + `tail_number`, `model`, `manufacturer`, `seat_capacity`, `manufacture_year`
- `dim_airport` (~2,000): key + `airport_name`, `iata_code`, `city`, `country`, `region`, `hub_size` (large/medium/small)
- `dim_date` (731 rows, 2 full years): key + `full_date`, `year`, `month`, `day_of_week`, `is_weekend`, `quarter`, `season`

Size justification (put in REPORT.md): ~200 airlines and ~2,000 commercial airports match real-world orders of magnitude; ~5,000 airframes gives a mid-cardinality dimension; 10M flights over 2 years ≈ 13.7K flights/day, plausible for a large regional slice of global traffic.

Write `sql/postgres_ddl.sql` and `sql/clickhouse_ddl.sql` with **identical column names**. Document type mappings in a comment block (TEXT↔String, TIMESTAMP↔DateTime, NUMERIC↔Decimal(12,2)).

- PostgreSQL: primary keys, FK constraints optional (note the choice), B-tree indexes on the 4 FK columns and `departure_ts` **created after load**.
- ClickHouse: `MergeTree`, `ORDER BY (date_id, origin_airport_id, flight_id)`, no partitioning (keep simple; note the decision). Note in REPORT.md that this key favors date/airport filters but not the Q8 aircraft lookup — an honest disclosure point.

**Verify:** DDL applies cleanly to both fresh containers.

## Phase 2 — Deterministic data generation

`scripts/generate_data.py`, seed fixed (`numpy.random.default_rng(42)`):

- Generate dimensions first, then the fact table sampling their keys.
- Realism requirements: airport traffic follows a **Zipf distribution** (a few mega-hubs, long tail of small airports); airline market share is also skewed; flight volume has weekly patterns (Mon/Fri peaks) and seasonal peaks (summer + December holidays); delays are right-skewed (most flights near on-time, a long tail of big delays — e.g. exponential/lognormal, worse in winter and at large hubs); `distance_km` and `fuel_liters` correlate with aircraft model and route; `passengers` bounded by the aircraft's `seat_capacity`; ~2-year timestamp range matching `dim_date`.
- Write CSVs to `data/` in chunks (don't hold 10M rows in memory at once).
- Print a small summary (row counts, date range, top-5 airports by traffic, mean/median delay) so the author can sanity-check skew.

**Verify:** run twice, diff the outputs — must be byte-identical (determinism proof; mention this in README).

## Phase 3 — Loading + validation

1. Load the **same CSVs** into both: Postgres via `COPY`, ClickHouse via `clickhouse-client --query "INSERT ... FORMAT CSVWithNames"` (or clickhouse-connect insert). Time each load and append to `results/load_times.csv`.
2. Create Postgres indexes after loading; `ANALYZE` Postgres, no special post-step for ClickHouse beyond waiting for merges.
3. `scripts/validate.py`: for every table, compare across both DBs: `COUNT(*)`, `SUM(passengers)`, `SUM(distance_km)`, `SUM(dep_delay_min)` (tolerance 1e-6 relative for floats), `MIN/MAX(departure_ts)`, and `COUNT(DISTINCT aircraft_id)`. Exit nonzero with a loud diff on any mismatch.

**Verify:** `make load && make validate` passes.

## Phase 4 — Query catalog (8 queries, dialect pairs)

Create `sql/queries/qN_pg.sql` and `qN_ch.sql`, semantically identical. Also create `sql/queries/catalog.md` listing for each query: plain-language description, category, and **hypothesis** (write the hypothesis before running anything).

1. **Q1 full-table aggregation:** global `COUNT(*)`, `SUM(passengers)`, `AVG(dep_delay_min)`, `SUM(distance_km)` over all 10M flights. Hypothesis: ClickHouse wins big (columnar scan of 3 columns).
2. **Q2 filtered aggregation:** average arrival delay for winter months (Dec–Feb) departing from large-hub airports only. Hypothesis: ClickHouse wins; margin smaller due to selectivity.
3. **Q3 high-cardinality GROUP BY:** total flights, passengers, and avg delay per `aircraft_id` (~5K groups) — or per (origin_airport_id, date_id) pair for a truly high-cardinality variant (thousands+ groups). Hypothesis: ClickHouse wins; hash aggregation costs both.
4. **Q4 star join (2 dims):** fact + airline + date → avg departure delay by carrier_type by month. Hypothesis: ClickHouse.
5. **Q5 full star join (all 4 dims):** passengers and avg delay by airline alliance × airport region × aircraft manufacturer × quarter. Hypothesis: uncertain — ClickHouse joins are its weaker area; smallest gap expected.
6. **Q6 top-N:** top 10 most delay-prone airports per region by avg arrival delay (min. flight count threshold, `ORDER BY ... LIMIT`). Hypothesis: ClickHouse.
7. **Q7 window function:** monthly passenger totals per airline with running total and month-over-month % change, or rank of airlines by punctuality per quarter. Hypothesis: mild ClickHouse edge.
8. **Q8 point lookup:** full flight history of one specific `aircraft_id` (tail number) — a few thousand rows out of 10M. Hypothesis: **PostgreSQL wins** via B-tree index on `aircraft_id`.

**Verify:** every query pair returns the **same result** on both DBs (compare row counts + a checksum of the result set; float tolerance). Save the comparison output to `results/correctness.txt`.

## Phase 5 — Benchmark runner

`scripts/benchmark.py`:

- Sequential per DB: benchmark PostgreSQL fully while ClickHouse container is **stopped**, then the reverse (isolation).
- Per query: 1 cold run (record separately), then 5 warm runs, client-side wall-clock timing, same method for both DBs.
- Output `results/raw_timings.csv` with columns: `db, query, run_type (cold|warm), run_index, seconds, rows_returned, timestamp`.
- Also capture `EXPLAIN ANALYZE` (Postgres) and `EXPLAIN` + `system.query_log` stats (ClickHouse) for Q1, Q5, Q8 into `results/explains/`.
- Record environment into `results/environment.txt`: host CPU/RAM/disk info, OS, Docker version, exact image digests.

**Verify:** `make benchmark` completes and `raw_timings.csv` has 8 queries × 2 DBs × (1 cold + 5 warm) rows.

## Phase 6 — Report generation

`scripts/report.py`:

- Aggregate to median / min / max per query per DB + speedup ratio.
- Charts to `results/`: (1) bar chart of median warm latency per query, both DBs, **log scale**; (2) speedup-ratio chart; (3) cold vs warm comparison (bonus).
- Emit a markdown results table for pasting into `REPORT.md`.

Then draft `REPORT.md` sections per the assignment: environment, schema diagram (Mermaid), methodology (tuning disclosure!), query catalog with hypotheses, results table, charts, analysis of Q1/Q5/Q8 referencing the EXPLAIN evidence, a nuanced verdict, and limitations (single node, synthetic data, no concurrency, Docker overhead, client-side timing). Mark clearly which hypotheses were wrong.

**Verify:** `make report` regenerates the table and charts from `raw_timings.csv` alone.

## Phase 7 — Final polish

1. Write `README.md`: prerequisites, one-command reproduction, expected runtime, layout overview.
2. Wipe everything (`make down && make clean`) and run `make all` from scratch on a clean checkout. Fix anything that breaks.
3. Confirm committed: raw timings, charts, explains, environment file. Confirm gitignored: `data/`.

## Definition of done checklist

- [ ] `make all` works end-to-end on a clean machine with Docker + Python
- [ ] Identical data in both DBs, `make validate` proves it and fails loudly on mismatch
- [ ] 8 queries covering all required categories, hypotheses written before measurement
- [ ] 5+ warm runs + cold run per query, median reported, isolation respected
- [ ] Tuning fully disclosed and symmetric in spirit
- [ ] Raw timings + environment record committed
- [ ] REPORT.md complete with 2+ charts and EXPLAIN-based analysis of ≥3 queries
- [ ] Every script commented well enough for the author to defend line-by-line
