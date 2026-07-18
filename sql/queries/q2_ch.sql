-- Q2: filtered aggregation -- avg arrival delay, winter months, large-hub origins only
-- (see catalog.md for hypothesis)
SELECT
    avg(f.arr_delay_min) AS avg_arr_delay_min,
    count()                AS total_flights
FROM fact_flights f
JOIN dim_date d    ON f.date_id = d.date_id
JOIN dim_airport a ON f.origin_airport_id = a.airport_id
WHERE d.season = 'winter'
  AND a.hub_size = 'large';
