-- Q3: high-cardinality GROUP BY -- totals per aircraft_id (~5,000 groups)
-- (see catalog.md for hypothesis)
SELECT
    aircraft_id,
    count()             AS total_flights,
    sum(passengers)     AS total_passengers,
    avg(dep_delay_min)  AS avg_dep_delay_min
FROM fact_flights
GROUP BY aircraft_id
ORDER BY aircraft_id;
