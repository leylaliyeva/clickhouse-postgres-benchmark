-- Q1: full-table aggregation over all 10M flights (see catalog.md for hypothesis)
SELECT
    count()             AS total_flights,
    sum(passengers)     AS total_passengers,
    avg(dep_delay_min)  AS avg_dep_delay_min,
    sum(distance_km)    AS total_distance_km
FROM fact_flights;
