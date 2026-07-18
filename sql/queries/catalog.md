# Query catalog

8 queries, each written as a semantically identical dialect pair
(`qN_pg.sql` / `qN_ch.sql`). Hypotheses below were written **before** any
query was ever timed (Phase 5) -- see REPORT.md for which ones held up.

---

### Q1 — full-table aggregation
**Files:** `q1_pg.sql` / `q1_ch.sql`
**Description:** Global `COUNT(*)`, `SUM(passengers)`, `AVG(dep_delay_min)`,
`SUM(distance_km)` over all 10,000,000 flights. No filter, no join.
**Category:** full-table aggregation
**Hypothesis:** ClickHouse wins big. It only has to read 3 of `fact_flights`'
11 columns off disk (columnar storage), while Postgres' row store must
touch every column of every row regardless of which ones are selected.

### Q2 — filtered aggregation
**Files:** `q2_pg.sql` / `q2_ch.sql`
**Description:** Average arrival delay for flights departing in winter
(`dim_date.season = 'winter'`) from large-hub airports
(`dim_airport.hub_size = 'large'`) only. A 2-table join (date, airport) with
a moderately selective filter.
**Category:** filtered aggregation
**Hypothesis:** ClickHouse still wins, but by a smaller margin than Q1 --
the filter's selectivity gives Postgres' indexes/planner more to work with,
narrowing the gap.

### Q3 — high-cardinality GROUP BY
**Files:** `q3_pg.sql` / `q3_ch.sql`
**Description:** Total flights, total passengers, and average departure
delay per `aircraft_id` (~5,000 groups).
**Category:** high-cardinality GROUP BY
**Hypothesis:** ClickHouse wins, but hash-aggregating ~5,000 groups over
10M rows is real work for both engines, so the margin should be smaller
than Q1's.

### Q4 — star join (2 dims)
**Files:** `q4_pg.sql` / `q4_ch.sql`
**Description:** `fact_flights` joined to `dim_airline` and `dim_date`:
average departure delay by `carrier_type`, broken out by (year, month) --
4 carrier types x 24 months = up to 96 groups.
**Category:** star join (2 dims)
**Hypothesis:** ClickHouse wins. Both dimensions are small enough to fit
comfortably in memory as hash-join build sides, so ClickHouse's raw scan
speed on the (still columnar) fact-side probe should dominate.

### Q5 — full star join (4 dims)
**Files:** `q5_pg.sql` / `q5_ch.sql`
**Description:** `fact_flights` joined to all four dimensions: passengers
and average departure delay by airline alliance x airport region x
aircraft manufacturer x quarter.
**Category:** star join (4 dims)
**Hypothesis:** Uncertain -- multi-way joins are ClickHouse's weaker area
(no cost-based join reordering, no merge/index joins the way Postgres has),
so this is the query where we'd expect the smallest ClickHouse advantage,
possibly even a Postgres win.

### Q6 — top-N
**Files:** `q6_pg.sql` / `q6_ch.sql`
**Description:** The 10 most delay-prone airports (by average arrival
delay), each shown with its region, restricted to airports with at least
1,000 flights so low-sample noise can't put a tiny airport at the top.
Plain `GROUP BY ... HAVING ... ORDER BY ... LIMIT 10`, not partitioned per
region (that would just be Q7's window-function technique applied here
too -- kept as one clean example of each technique instead).
**Category:** top-N
**Hypothesis:** ClickHouse wins, similar reasoning to Q3 -- one join,
one group-by, then a cheap sort of ~2,000 groups down to 10.

### Q7 — window function
**Files:** `q7_pg.sql` / `q7_ch.sql`
**Description:** Monthly passenger totals per airline, with a running
total (`SUM() OVER (... ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)`)
and month-over-month % change (`LAG()` / ClickHouse's `lagInFrame()`).
**Category:** window function
**Hypothesis:** Mild ClickHouse edge. Window functions are a more mature,
heavily-optimized code path in Postgres than in ClickHouse (added later,
fewer years of tuning), so the usual columnar-scan advantage should be
partially offset here.

### Q8 — point lookup
**Files:** `q8_pg.sql` / `q8_ch.sql`
**Description:** Full flight history for one specific `aircraft_id`
(surrogate key for a tail number) -- roughly 2,000 rows out of 10M
(10M flights / 5,000 airframes, sampled uniformly).
**Category:** point lookup
**Hypothesis:** PostgreSQL wins, clearly. Postgres has a dedicated B-tree
index on `aircraft_id` (created post-load, see `postgres_ddl.sql`) that
turns this into an index seek touching ~2,000 rows. ClickHouse's
`MergeTree` sort key is `(date_id, origin_airport_id, flight_id)` --
`aircraft_id` isn't a prefix of it, so ClickHouse must scan (and decompress)
the whole `aircraft_id` column across all 10M rows. This asymmetry is the
deliberate, disclosed point of Q8: it's the one query designed to favor
Postgres, to keep the benchmark honest about where each engine wins.
