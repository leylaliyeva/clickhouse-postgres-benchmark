-- Q6: top-N -- top 10 most delay-prone airports (region shown for context),
-- min. 1,000-flight sample size so tiny airports can't dominate on noise
-- (see catalog.md for hypothesis)
SELECT
    ap.airport_id,
    ap.airport_name,
    ap.region,
    COUNT(*)              AS total_flights,
    AVG(f.arr_delay_min)   AS avg_arr_delay_min
FROM fact_flights f
JOIN dim_airport ap ON f.origin_airport_id = ap.airport_id
GROUP BY ap.airport_id, ap.airport_name, ap.region
HAVING COUNT(*) >= 1000
ORDER BY avg_arr_delay_min DESC
LIMIT 10;
