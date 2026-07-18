-- =============================================================================
-- ClickHouse DDL — flight operations star schema
-- =============================================================================
-- Column names are identical to sql/postgres_ddl.sql; see that file for the
-- full type-mapping table. Design choices specific to ClickHouse:
--
--   * All tables use MergeTree. Dimension tables are small (<=5,000 rows) so
--     their ORDER BY is just their surrogate key — good enough for the point
--     lookups joins need; no need for anything cleverer at that size.
--   * fact_flights uses ORDER BY (date_id, origin_airport_id, flight_id), a
--     deliberate choice matching the query catalog: most queries (Q1-Q7)
--     filter or group by date and/or airport, so a sparse primary index on
--     those columns lets ClickHouse skip whole granules instead of scanning
--     everything.
--     HONEST DISCLOSURE: this key does NOT help Q8 (point lookup of one
--     aircraft_id's full flight history) at all — aircraft_id isn't a
--     prefix of the sort key, so that query degrades to a full-column
--     scan-and-filter in ClickHouse, while PostgreSQL answers it via a
--     dedicated B-tree index on aircraft_id (see postgres_ddl.sql). This is
--     the intended, disclosed trade-off behind Q8's hypothesis
--     ("PostgreSQL wins") — see sql/queries/catalog.md and REPORT.md.
--   * No partitioning (no PARTITION BY). 10M rows fits comfortably in a
--     handful of parts without partitioning; adding it here would be extra
--     operational complexity (merges, part explosion) for no benefit at
--     this scale, and none of the 8 queries need it.
--   * No FOREIGN KEY constraints — ClickHouse doesn't support them at all.
--     See postgres_ddl.sql for why PostgreSQL also omits them (symmetry).
-- =============================================================================

-- ---------------------------------------------------------------------------
-- Dimension: airlines (~200 rows)
-- ---------------------------------------------------------------------------
CREATE TABLE dim_airline (
    airline_id      UInt32,
    airline_name    String,
    iata_code       String,
    country         String,
    alliance        Nullable(String),      -- nullable: not every airline is in an alliance
    carrier_type    String                 -- one of: legacy, low-cost, regional, cargo
)
ENGINE = MergeTree
ORDER BY airline_id;

-- ---------------------------------------------------------------------------
-- Dimension: individual airframes (~5,000 rows)
-- ---------------------------------------------------------------------------
CREATE TABLE dim_aircraft (
    aircraft_id       UInt32,
    tail_number       String,
    model             String,
    manufacturer      String,
    seat_capacity     UInt16,
    manufacture_year  UInt16
)
ENGINE = MergeTree
ORDER BY aircraft_id;

-- ---------------------------------------------------------------------------
-- Dimension: airports (~2,000 rows)
-- ---------------------------------------------------------------------------
CREATE TABLE dim_airport (
    airport_id      UInt32,
    airport_name    String,
    iata_code       String,
    city            String,
    country         String,
    region          String,
    hub_size        String                 -- one of: large, medium, small
)
ENGINE = MergeTree
ORDER BY airport_id;

-- ---------------------------------------------------------------------------
-- Dimension: calendar (731 rows = 2 full years)
-- ---------------------------------------------------------------------------
CREATE TABLE dim_date (
    date_id         UInt32,
    full_date       Date,
    year            UInt16,
    month           UInt16,
    day_of_week     UInt16,                -- 0 = Monday .. 6 = Sunday
    is_weekend      UInt8,                 -- 0/1 boolean
    quarter         UInt16,                -- 1..4
    season          String                 -- one of: winter, spring, summer, fall
)
ENGINE = MergeTree
ORDER BY date_id;

-- ---------------------------------------------------------------------------
-- Fact: individual flights (~10,000,000 rows)
-- ---------------------------------------------------------------------------
CREATE TABLE fact_flights (
    flight_id           UInt32,
    airline_id          UInt32,
    aircraft_id         UInt32,
    origin_airport_id   UInt32,
    date_id             UInt32,
    departure_ts        DateTime,
    passengers          UInt16,
    distance_km         Decimal(12,2),
    dep_delay_min       Int32,             -- can be negative (early departure)
    arr_delay_min       Int32,             -- can be negative (early arrival)
    fuel_liters         Decimal(12,2)
)
ENGINE = MergeTree
ORDER BY (date_id, origin_airport_id, flight_id);
-- No PARTITION BY — see comment block above.
