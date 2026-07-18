-- Q7: window function -- monthly passenger totals per airline, with a running
-- total and month-over-month % change (see catalog.md for hypothesis)
WITH monthly AS (
    SELECT
        f.airline_id       AS airline_id,
        d.year              AS year,
        d.month             AS month,
        SUM(f.passengers)   AS monthly_passengers
    FROM fact_flights f
    JOIN dim_date d ON f.date_id = d.date_id
    GROUP BY f.airline_id, d.year, d.month
)
SELECT
    airline_id,
    year,
    month,
    monthly_passengers,
    SUM(monthly_passengers) OVER (
        PARTITION BY airline_id ORDER BY year, month
        ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
    ) AS running_total_passengers,
    -- explicit ::numeric cast: Postgres does INTEGER division for two
    -- bigint operands (would silently truncate), unlike ClickHouse's `/`
    -- which always returns a float -- cast here keeps both engines aligned.
    (monthly_passengers - LAG(monthly_passengers) OVER (PARTITION BY airline_id ORDER BY year, month))::numeric
        / NULLIF(LAG(monthly_passengers) OVER (PARTITION BY airline_id ORDER BY year, month), 0)
        * 100.0 AS mom_pct_change
FROM monthly
ORDER BY airline_id, year, month;
