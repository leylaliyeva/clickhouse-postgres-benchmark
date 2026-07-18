-- Q5: full star join (all 4 dims) -- passengers & avg delay by
-- alliance x region x manufacturer x quarter (see catalog.md for hypothesis)
SELECT
    al.alliance,
    ap.region,
    ac.manufacturer,
    d.quarter,
    SUM(f.passengers)     AS total_passengers,
    AVG(f.dep_delay_min)   AS avg_dep_delay_min
FROM fact_flights f
JOIN dim_airline al  ON f.airline_id = al.airline_id
JOIN dim_airport ap  ON f.origin_airport_id = ap.airport_id
JOIN dim_aircraft ac ON f.aircraft_id = ac.aircraft_id
JOIN dim_date d      ON f.date_id = d.date_id
GROUP BY al.alliance, ap.region, ac.manufacturer, d.quarter
ORDER BY al.alliance, ap.region, ac.manufacturer, d.quarter;
