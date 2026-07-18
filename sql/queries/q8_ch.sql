-- Q8: point lookup -- full flight history of one aircraft (a few thousand
-- rows out of 10M). aircraft_id is the surrogate key for the airframe's
-- tail number (see dim_aircraft.tail_number). ORDER BY (date_id,
-- origin_airport_id, flight_id) does NOT help this query at all -- that's
-- the deliberate, disclosed trade-off (see sql/clickhouse_ddl.sql and
-- catalog.md for hypothesis).
SELECT *
FROM fact_flights
WHERE aircraft_id = 2500
ORDER BY departure_ts;
