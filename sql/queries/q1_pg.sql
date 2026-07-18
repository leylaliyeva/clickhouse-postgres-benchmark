-- Q1: full-table aggregation over all 10M flights (see catalog.md for hypothesis)
SELECT
    COUNT(*)            AS total_flights,
    SUM(passengers)      AS total_passengers,
    AVG(dep_delay_min)   AS avg_dep_delay_min,
    SUM(distance_km)     AS total_distance_km
FROM fact_flights;
