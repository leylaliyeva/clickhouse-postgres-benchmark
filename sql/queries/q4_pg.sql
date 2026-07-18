-- Q4: star join (2 dims) -- avg departure delay by carrier_type, by (year, month)
-- (see catalog.md for hypothesis)
SELECT
    al.carrier_type,
    d.year,
    d.month,
    COUNT(*)              AS total_flights,
    AVG(f.dep_delay_min)   AS avg_dep_delay_min
FROM fact_flights f
JOIN dim_airline al ON f.airline_id = al.airline_id
JOIN dim_date d     ON f.date_id = d.date_id
GROUP BY al.carrier_type, d.year, d.month
ORDER BY al.carrier_type, d.year, d.month;
