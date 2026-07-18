-- Q8: point lookup -- full flight history of one aircraft (a few thousand
-- rows out of 10M). aircraft_id is the surrogate key for the airframe's
-- tail number (see dim_aircraft.tail_number); filtering on aircraft_id
-- directly is what the Postgres B-tree index on that column targets
-- (see catalog.md for hypothesis).
SELECT *
FROM fact_flights
WHERE aircraft_id = 2500
ORDER BY departure_ts;
