-- =============================================================================
-- PostgreSQL DDL — flight operations star schema
-- =============================================================================
--
-- Type mapping between this file and sql/clickhouse_ddl.sql (columns are
-- named identically in both files; only the physical type differs where the
-- two engines' type systems don't line up 1:1):
--
--   PostgreSQL              ClickHouse           Used for
--   -----------------------------------------------------------------------
--   TEXT / VARCHAR(n)       String               names, codes, categories
--   DATE                    Date                 dim_date.full_date
--   TIMESTAMP               DateTime             fact_flights.departure_ts
--   INTEGER (non-negative)  UInt32               surrogate/FK id columns
--   INTEGER (signed)        Int32                dep_delay_min, arr_delay_min
--                                                 (early departure/arrival -> negative)
--   SMALLINT (non-negative) UInt16               passengers, year, month, ...
--   BOOLEAN                 UInt8 (0/1)          dim_date.is_weekend
--   NUMERIC(12,2)           Decimal(12,2)        distance_km, fuel_liters
--
-- Design choices (full write-up goes in REPORT.md "Methodology"):
--   * No FOREIGN KEY constraints. ClickHouse has no FK enforcement at all, so
--     adding them only on the PostgreSQL side would make the two schemas
--     asymmetric and would slow PostgreSQL's bulk COPY with per-row FK
--     lookups. Referential integrity is instead checked post-load by
--     scripts/validate.py, and dimension tables are always loaded before
--     the fact table.
--   * PRIMARY KEYs ARE created here (every table gets one — they're how each
--     engine's loader/validator identifies a row), but the four secondary
--     B-tree indexes on fact_flights' FK columns plus departure_ts are
--     deliberately NOT created up front — see the "post-load indexes"
--     section at the bottom. They're (re-)applied by
--     scripts/load_postgres.py AFTER COPY finishes, so bulk-loading 10M
--     rows doesn't pay the cost of maintaining them row-by-row. They're
--     included in this file too (rather than a separate .sql) so the whole
--     schema lives in one place and this file can still be applied
--     standalone to a fresh, empty database for the Phase 1 verification —
--     CREATE INDEX on an empty table is instant either way.
-- =============================================================================

-- ---------------------------------------------------------------------------
-- Dimension: airlines (~200 rows)
-- ---------------------------------------------------------------------------
CREATE TABLE dim_airline (
    airline_id      INTEGER PRIMARY KEY,
    airline_name    TEXT NOT NULL,
    iata_code       VARCHAR(3) NOT NULL,
    country         TEXT NOT NULL,
    alliance        TEXT,                  -- nullable: not every airline is in an alliance
    carrier_type    TEXT NOT NULL          -- one of: legacy, low-cost, regional, cargo
);

-- ---------------------------------------------------------------------------
-- Dimension: individual airframes (~5,000 rows)
-- ---------------------------------------------------------------------------
CREATE TABLE dim_aircraft (
    aircraft_id       INTEGER PRIMARY KEY,
    tail_number       VARCHAR(10) NOT NULL,
    model             TEXT NOT NULL,
    manufacturer      TEXT NOT NULL,
    seat_capacity     SMALLINT NOT NULL,
    manufacture_year  SMALLINT NOT NULL
);

-- ---------------------------------------------------------------------------
-- Dimension: airports (~2,000 rows)
-- ---------------------------------------------------------------------------
CREATE TABLE dim_airport (
    airport_id      INTEGER PRIMARY KEY,
    airport_name    TEXT NOT NULL,
    iata_code       VARCHAR(3) NOT NULL,
    city            TEXT NOT NULL,
    country         TEXT NOT NULL,
    region          TEXT NOT NULL,
    hub_size        TEXT NOT NULL          -- one of: large, medium, small
);

-- ---------------------------------------------------------------------------
-- Dimension: calendar (731 rows = 2 full years)
-- ---------------------------------------------------------------------------
CREATE TABLE dim_date (
    date_id         INTEGER PRIMARY KEY,
    full_date       DATE NOT NULL,
    year            SMALLINT NOT NULL,
    month           SMALLINT NOT NULL,
    day_of_week     SMALLINT NOT NULL,     -- 0 = Monday .. 6 = Sunday
    is_weekend      BOOLEAN NOT NULL,
    quarter         SMALLINT NOT NULL,     -- 1..4
    season          TEXT NOT NULL          -- one of: winter, spring, summer, fall
);

-- ---------------------------------------------------------------------------
-- Fact: individual flights (~10,000,000 rows)
-- ---------------------------------------------------------------------------
CREATE TABLE fact_flights (
    flight_id           INTEGER PRIMARY KEY,
    airline_id          INTEGER NOT NULL,
    aircraft_id         INTEGER NOT NULL,
    origin_airport_id   INTEGER NOT NULL,
    date_id             INTEGER NOT NULL,
    departure_ts        TIMESTAMP NOT NULL,
    passengers          SMALLINT NOT NULL,
    distance_km         NUMERIC(12,2) NOT NULL,
    dep_delay_min       INTEGER NOT NULL,  -- can be negative (early departure)
    arr_delay_min       INTEGER NOT NULL,  -- can be negative (early arrival)
    fuel_liters         NUMERIC(12,2) NOT NULL
);

-- =============================================================================
-- Post-load indexes (Phase 3). Re-run/executed by scripts/load_postgres.py
-- AFTER the COPY into fact_flights finishes — see the design-choices note
-- above for why they're not created before the bulk load.
-- =============================================================================
CREATE INDEX idx_fact_flights_airline_id        ON fact_flights (airline_id);
CREATE INDEX idx_fact_flights_aircraft_id       ON fact_flights (aircraft_id);
CREATE INDEX idx_fact_flights_origin_airport_id ON fact_flights (origin_airport_id);
CREATE INDEX idx_fact_flights_date_id           ON fact_flights (date_id);
CREATE INDEX idx_fact_flights_departure_ts      ON fact_flights (departure_ts);
