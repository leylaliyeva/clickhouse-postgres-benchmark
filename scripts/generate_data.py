#!/usr/bin/env python3
# generate_data.py — deterministic synthetic data for the flight-operations
# star schema (sql/postgres_ddl.sql / sql/clickhouse_ddl.sql).
#
# Determinism contract: everything flows from ONE seeded
# numpy.random.default_rng(RNG_SEED) generator, called in a fixed order.
# Given the same code + seed, PCG64 (numpy's default bit generator) produces
# a bit-identical draw sequence every run, so two runs of this script must
# produce byte-identical CSVs — that's what Phase 2's verification step
# checks (`diff` on two runs). To keep that guarantee:
#   * never read wall-clock time, environment randomness, or iterate a
#     python `set()` (hash-randomized order) into the output;
#   * only ever draw from the single shared `rng`, in the same call order;
#   * format floats explicitly (f"{x:.2f}") rather than relying on str()/repr,
#     which can vary in edge cases.
#
# NULL convention: the one nullable column (dim_airline.alliance) is written
# as an empty CSV field for NULL. scripts/load_postgres.py and
# scripts/load_clickhouse.py (Phase 3) must be configured to treat an empty
# field as NULL, not the literal string "".
import csv
import itertools
import os
import string
import sys
import time
from datetime import date, timedelta

import numpy as np

RNG_SEED = 42
DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")

N_AIRLINES = 200
N_AIRCRAFT = 5_000
N_AIRPORTS = 2_000
DEFAULT_N_FLIGHTS = 10_000_000
CHUNK_SIZE = 500_000  # rows generated/written per fact_flights batch

# 2 full years -> 731 rows in dim_date (2023 has 365 days, 2024 is a leap
# year with 366, 365 + 366 = 731).
START_DATE = date(2023, 1, 1)
END_DATE = date(2024, 12, 31)

# Real country names used only as plausible labels for synthetic
# airlines/airports; mapped to a region for dim_airport.region.
COUNTRY_REGION = {
    "United States": "North America", "Canada": "North America", "Mexico": "North America",
    "Brazil": "South America", "Argentina": "South America", "Chile": "South America",
    "Colombia": "South America", "Peru": "South America",
    "United Kingdom": "Europe", "France": "Europe", "Germany": "Europe", "Spain": "Europe",
    "Italy": "Europe", "Netherlands": "Europe", "Switzerland": "Europe", "Sweden": "Europe",
    "Norway": "Europe", "Poland": "Europe", "Portugal": "Europe", "Ireland": "Europe", "Greece": "Europe",
    "United Arab Emirates": "Middle East", "Qatar": "Middle East", "Saudi Arabia": "Middle East",
    "Turkey": "Middle East", "Israel": "Middle East",
    "South Africa": "Africa", "Egypt": "Africa", "Kenya": "Africa", "Nigeria": "Africa", "Morocco": "Africa",
    "China": "Asia", "Japan": "Asia", "South Korea": "Asia", "India": "Asia", "Singapore": "Asia",
    "Thailand": "Asia", "Indonesia": "Asia", "Vietnam": "Asia", "Malaysia": "Asia",
    "Australia": "Oceania", "New Zealand": "Oceania",
}
COUNTRIES = list(COUNTRY_REGION.keys())  # dict preserves insertion order -> stable across runs

# Word parts combined deterministically (via a seeded permutation) into
# ~200 unique airline names and ~2,000 unique city names, rather than
# hard-coding thousands of real names.
AIRLINE_PREFIXES = [
    "Alpha", "Blue", "Sky", "Global", "Pacific", "Continental", "Northern", "Southern",
    "Eastern", "Western", "Royal", "Star", "Sun", "Coastal", "Highland", "Metro", "Trans",
    "Frontier", "Summit", "Horizon", "Silver", "Golden", "Atlas", "Falcon", "Eagle", "Delta",
    "Nova", "Prime", "Union", "Regional",
]
AIRLINE_SUFFIXES = ["Air", "Airlines", "Airways", "Aviation", "Express", "Wings", "Jet", "Connect"]

CITY_PREFIXES = [
    "North", "South", "East", "West", "New", "Port", "Lake", "Fort", "Mount", "San", "Santa",
    "Saint", "Upper", "Lower", "Old", "Green", "River", "Spring", "Sunny", "Cedar", "Maple",
    "Pine", "Oak", "Birch", "Silver", "Golden", "Iron", "Stone", "Clear", "Bright", "Grand",
    "Little", "Big", "High", "Deep", "Fair", "Rose", "Star", "Bay", "Cape", "Twin", "Great",
    "Crystal", "Amber", "Sage", "Cliff", "Broad", "White", "Red", "Blue", "Black",
]
CITY_SUFFIXES = [
    "town", "ville", "burg", "field", "ford", "port", "haven", "view", "dale", "wood", "land",
    "shire", "brook", "ridge", "falls", "springs", "creek", "bridge", "cross", "gate", "harbor",
    "point", "bay", "hill", "valley", "forest", "grove", "meadow", "crest", "glen", "city",
    "borough", "junction", "landing", "heights", "mouth", "stead", "wick", "ton", "side", "wold",
]
# len(CITY_PREFIXES) * len(CITY_SUFFIXES) must stay >= N_AIRPORTS (2,000) so
# generate_dim_airport() below can always draw enough unique combinations.

# (model, manufacturer, seat_min, seat_max, dist_min_km, dist_max_km, burn_l_per_km, fleet_weight)
# fleet_weight is the probability an airframe is this model; narrow-body
# short/medium-haul jets dominate real-world fleets, so they get the bulk of
# the weight. Weights sum to 1.0.
AIRCRAFT_MODELS = [
    ("A320", "Airbus", 140, 180, 400, 3500, 3.0, 0.20),
    ("A321", "Airbus", 180, 220, 500, 4000, 3.3, 0.12),
    ("B737", "Boeing", 140, 180, 400, 3500, 2.9, 0.18),
    ("B738", "Boeing", 160, 190, 450, 3800, 3.1, 0.10),
    ("E175", "Embraer", 70, 88, 300, 2500, 1.8, 0.10),
    ("CRJ900", "Bombardier", 76, 90, 300, 2000, 1.7, 0.08),
    ("ATR72", "ATR", 68, 78, 200, 1200, 1.2, 0.08),
    ("A330", "Airbus", 260, 300, 3000, 12000, 6.5, 0.05),
    ("B777", "Boeing", 300, 380, 3000, 13000, 7.8, 0.04),
    ("A350", "Airbus", 300, 350, 4000, 15000, 7.0, 0.03),
    ("B787", "Boeing", 250, 330, 4000, 14000, 6.0, 0.02),
]

CARRIER_TYPES = ["legacy", "low-cost", "regional", "cargo"]
CARRIER_TYPE_P = [0.3, 0.3, 0.3, 0.1]
ALLIANCES = ["Star Alliance", "oneworld", "SkyTeam"]


def unique_codes(rng, alphabet_size_letters, code_length, n):
    """n unique uppercase codes of code_length letters, in a seeded-random order."""
    all_codes = ["".join(c) for c in itertools.product(string.ascii_uppercase, repeat=code_length)]
    idx = rng.permutation(len(all_codes))[:n]
    return [all_codes[i] for i in idx]


def write_csv(path, header, rows):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


# -----------------------------------------------------------------------
# dim_date — 731 rows, 2 full calendar years
# -----------------------------------------------------------------------
def generate_dim_date():
    n_days = (END_DATE - START_DATE).days + 1
    rows = []
    day_offset_by_date_id = np.empty(n_days, dtype=np.int64)
    month_by_date_id = np.empty(n_days, dtype=np.int64)
    weight_by_date_id = np.empty(n_days, dtype=np.float64)

    # Weekly pattern: business-travel peaks Mon/Fri, quieter weekends.
    weekday_factor = {0: 1.15, 1: 0.95, 2: 0.95, 3: 1.0, 4: 1.15, 5: 0.75, 6: 0.85}
    # Seasonal pattern: summer + December holidays busier, Jan/Feb quieter.
    month_factor = {1: 0.9, 2: 0.9, 3: 1.0, 4: 1.0, 5: 1.05, 6: 1.2, 7: 1.3, 8: 1.25,
                     9: 1.0, 10: 1.0, 11: 1.0, 12: 1.3}
    season_by_month = {12: "winter", 1: "winter", 2: "winter",
                        3: "spring", 4: "spring", 5: "spring",
                        6: "summer", 7: "summer", 8: "summer",
                        9: "fall", 10: "fall", 11: "fall"}

    d = START_DATE
    for date_id in range(1, n_days + 1):
        dow = d.weekday()  # Monday=0 .. Sunday=6, matches the DDL comment
        is_weekend = 1 if dow in (5, 6) else 0
        quarter = (d.month - 1) // 3 + 1
        rows.append([date_id, d.isoformat(), d.year, d.month, dow, is_weekend, quarter, season_by_month[d.month]])
        day_offset_by_date_id[date_id - 1] = (d - START_DATE).days
        month_by_date_id[date_id - 1] = d.month
        weight_by_date_id[date_id - 1] = weekday_factor[dow] * month_factor[d.month]
        d += timedelta(days=1)

    write_csv(os.path.join(DATA_DIR, "dim_date.csv"),
              ["date_id", "full_date", "year", "month", "day_of_week", "is_weekend", "quarter", "season"],
              rows)

    date_prob = weight_by_date_id / weight_by_date_id.sum()
    return n_days, day_offset_by_date_id, month_by_date_id, date_prob


# -----------------------------------------------------------------------
# dim_airline — ~200 rows, Zipf-skewed market share
# -----------------------------------------------------------------------
def generate_dim_airline(rng):
    combos = list(itertools.product(AIRLINE_PREFIXES, AIRLINE_SUFFIXES))
    assert len(combos) >= N_AIRLINES, "not enough airline prefix/suffix combos for N_AIRLINES"
    combo_idx = rng.permutation(len(combos))[:N_AIRLINES]
    names = [f"{combos[i][0]} {combos[i][1]}" for i in combo_idx]
    codes = unique_codes(rng, 26, 2, N_AIRLINES)
    countries = rng.choice(COUNTRIES, size=N_AIRLINES)
    carrier_type = rng.choice(CARRIER_TYPES, size=N_AIRLINES, p=CARRIER_TYPE_P)

    is_legacy = carrier_type == "legacy"
    alliance_roll = rng.random(N_AIRLINES)
    has_alliance = is_legacy & (alliance_roll < 0.7)
    alliance_idx = rng.integers(0, len(ALLIANCES), size=N_AIRLINES)
    alliance = np.where(has_alliance, np.array(ALLIANCES)[alliance_idx], "")  # "" = NULL, see header note

    # Market share: a handful of dominant carriers, long tail of small ones
    # (less extreme than airport traffic -- s=0.9 vs airports' s=1.2).
    ranks = np.arange(1, N_AIRLINES + 1)
    raw_weights = 1.0 / ranks ** 0.9
    perm = rng.permutation(N_AIRLINES)
    weights_shuffled = raw_weights[perm]
    market_share_prob = weights_shuffled / weights_shuffled.sum()

    rows = [[i + 1, names[i], codes[i], countries[i], alliance[i], carrier_type[i]] for i in range(N_AIRLINES)]
    write_csv(os.path.join(DATA_DIR, "dim_airline.csv"),
              ["airline_id", "airline_name", "iata_code", "country", "alliance", "carrier_type"],
              rows)
    return market_share_prob


# -----------------------------------------------------------------------
# dim_aircraft — ~5,000 individual airframes
# -----------------------------------------------------------------------
def generate_dim_aircraft(rng):
    weights = np.array([m[7] for m in AIRCRAFT_MODELS])
    model_idx = rng.choice(len(AIRCRAFT_MODELS), size=N_AIRCRAFT, p=weights)

    seat_capacity = np.empty(N_AIRCRAFT, dtype=np.int64)
    dist_min = np.empty(N_AIRCRAFT, dtype=np.float64)
    dist_max = np.empty(N_AIRCRAFT, dtype=np.float64)
    burn_rate = np.empty(N_AIRCRAFT, dtype=np.float64)
    model_name = np.empty(N_AIRCRAFT, dtype=object)
    manufacturer = np.empty(N_AIRCRAFT, dtype=object)

    for m_idx, (name, manuf, seat_min, seat_max, dmin, dmax, burn, _w) in enumerate(AIRCRAFT_MODELS):
        mask = model_idx == m_idx
        n = int(mask.sum())
        if n == 0:
            continue
        seat_capacity[mask] = rng.integers(seat_min, seat_max + 1, size=n)
        dist_min[mask] = dmin
        dist_max[mask] = dmax
        burn_rate[mask] = burn
        model_name[mask] = name
        manufacturer[mask] = manuf

    manufacture_year = rng.integers(1995, 2024, size=N_AIRCRAFT)  # 2023 inclusive
    tail_numbers = [f"N{i:05d}" for i in range(1, N_AIRCRAFT + 1)]

    rows = [
        [i + 1, tail_numbers[i], model_name[i], manufacturer[i], int(seat_capacity[i]), int(manufacture_year[i])]
        for i in range(N_AIRCRAFT)
    ]
    write_csv(os.path.join(DATA_DIR, "dim_aircraft.csv"),
              ["aircraft_id", "tail_number", "model", "manufacturer", "seat_capacity", "manufacture_year"],
              rows)
    return seat_capacity, dist_min, dist_max, burn_rate


# -----------------------------------------------------------------------
# dim_airport — ~2,000 rows, Zipf-skewed traffic (a few mega-hubs, long tail)
# -----------------------------------------------------------------------
def generate_dim_airport(rng):
    combos = list(itertools.product(CITY_PREFIXES, CITY_SUFFIXES))
    assert len(combos) >= N_AIRPORTS, "not enough city prefix/suffix combos for N_AIRPORTS"
    combo_idx = rng.permutation(len(combos))[:N_AIRPORTS]
    cities = [f"{combos[i][0]}{combos[i][1]}" for i in combo_idx]
    codes = unique_codes(rng, 26, 3, N_AIRPORTS)
    countries = rng.choice(COUNTRIES, size=N_AIRPORTS)
    regions = np.array([COUNTRY_REGION[c] for c in countries])

    # Zipf traffic weights by rank, then shuffle rank<->airport_id together
    # so hub_size isn't trivially correlated with generation order.
    ranks = np.arange(1, N_AIRPORTS + 1)
    raw_weights = 1.0 / ranks ** 1.2
    hub_size_by_rank = np.empty(N_AIRPORTS, dtype=object)
    hub_size_by_rank[:100] = "large"     # top 5%: mega-hubs
    hub_size_by_rank[100:400] = "medium"  # next 15%
    hub_size_by_rank[400:] = "small"      # remaining 80%: long tail

    perm = rng.permutation(N_AIRPORTS)
    weights_shuffled = raw_weights[perm]
    hub_size = hub_size_by_rank[perm]
    traffic_prob = weights_shuffled / weights_shuffled.sum()

    suffix_by_hub = {"large": "International Airport", "medium": "Regional Airport", "small": "Airport"}
    names = [f"{cities[i]} {suffix_by_hub[hub_size[i]]}" for i in range(N_AIRPORTS)]

    rows = [
        [i + 1, names[i], codes[i], cities[i], countries[i], regions[i], hub_size[i]]
        for i in range(N_AIRPORTS)
    ]
    write_csv(os.path.join(DATA_DIR, "dim_airport.csv"),
              ["airport_id", "airport_name", "iata_code", "city", "country", "region", "hub_size"],
              rows)

    # Delay-scale multiplier used later: congestion is worse at big hubs.
    hub_delay_multiplier = np.where(hub_size == "large", 1.4, np.where(hub_size == "medium", 1.15, 1.0))
    return traffic_prob, hub_delay_multiplier, codes, names


# -----------------------------------------------------------------------
# fact_flights — the big one, generated and written in chunks
# -----------------------------------------------------------------------
def generate_fact_flights(rng, n_flights, n_days, day_offset_by_date_id, month_by_date_id, date_prob,
                           market_share_prob, seat_capacity, dist_min, dist_max, burn_rate,
                           airport_traffic_prob, hub_delay_multiplier):
    airline_ids_domain = np.arange(1, N_AIRLINES + 1)
    aircraft_ids_domain = np.arange(1, N_AIRCRAFT + 1)
    airport_ids_domain = np.arange(1, N_AIRPORTS + 1)
    date_ids_domain = np.arange(1, n_days + 1)

    base_dep_delay_scale = 12.0  # minutes, baseline exponential scale

    path = os.path.join(DATA_DIR, "fact_flights.csv")
    header = ["flight_id", "airline_id", "aircraft_id", "origin_airport_id", "date_id", "departure_ts",
              "passengers", "distance_km", "dep_delay_min", "arr_delay_min", "fuel_liters"]

    airport_traffic_counts = np.zeros(N_AIRPORTS + 1, dtype=np.int64)  # index 0 unused
    dep_delay_chunks = []
    passengers_sum = 0
    distance_sum = 0.0

    written = 0
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)

        while written < n_flights:
            n = min(CHUNK_SIZE, n_flights - written)

            flight_id = np.arange(written + 1, written + n + 1)
            airline_id = rng.choice(airline_ids_domain, size=n, p=market_share_prob)
            aircraft_id = rng.choice(aircraft_ids_domain, size=n)  # uniform: no airline<->fleet coupling modeled
            origin_airport_id = rng.choice(airport_ids_domain, size=n, p=airport_traffic_prob)
            date_id = rng.choice(date_ids_domain, size=n, p=date_prob)

            # departure_ts = calendar day (from date_id) + a random time of day
            day_off = day_offset_by_date_id[date_id - 1]
            seconds_of_day = rng.integers(0, 86400, size=n)
            base = np.datetime64(START_DATE.isoformat())
            departure_ts = base + day_off.astype("timedelta64[D]") + seconds_of_day.astype("timedelta64[s]")
            departure_ts_str = np.char.replace(departure_ts.astype("datetime64[s]").astype(str), "T", " ")

            # passengers: bounded by the assigned aircraft's seat_capacity,
            # via a realistic load factor (Beta(8,2) -> mean ~0.8, skewed high)
            cap = seat_capacity[aircraft_id - 1]
            load_factor = rng.beta(8, 2, size=n)
            passengers = np.round(cap * load_factor).astype(np.int64)
            passengers = np.clip(passengers, 0, cap)

            # distance_km: within the assigned aircraft model's typical range
            dmin = dist_min[aircraft_id - 1]
            dmax = dist_max[aircraft_id - 1]
            distance_km = rng.uniform(dmin, dmax)

            # fuel_liters: distance * the model's burn rate, with engine/route noise
            burn = burn_rate[aircraft_id - 1]
            fuel_noise = rng.normal(1.0, 0.08, size=n)
            fuel_liters = np.clip(distance_km * burn * fuel_noise, 1.0, None)

            # dep_delay_min: right-skewed (exponential), worse in winter and
            # at large hubs; shifted left so early departures (negative) can occur.
            month = month_by_date_id[date_id - 1]
            is_winter = np.isin(month, [12, 1, 2])
            hub_mult = hub_delay_multiplier[origin_airport_id - 1]
            effective_scale = base_dep_delay_scale * np.where(is_winter, 1.6, 1.0) * hub_mult
            dep_delay_min = np.round(rng.exponential(effective_scale) - 8.0).astype(np.int64)

            # arr_delay_min: departure delay plus small en-route variability
            # (can partly recover delay in flight, or lose more time)
            arr_noise = rng.normal(0, 6, size=n)
            arr_delay_min = np.round(dep_delay_min + arr_noise).astype(np.int64)

            distance_km_str = [f"{v:.2f}" for v in distance_km]
            fuel_liters_str = [f"{v:.2f}" for v in fuel_liters]

            w.writerows(zip(
                flight_id.tolist(), airline_id.tolist(), aircraft_id.tolist(), origin_airport_id.tolist(),
                date_id.tolist(), departure_ts_str.tolist(), passengers.tolist(), distance_km_str,
                dep_delay_min.tolist(), arr_delay_min.tolist(), fuel_liters_str,
            ))

            airport_traffic_counts += np.bincount(origin_airport_id, minlength=N_AIRPORTS + 1)
            dep_delay_chunks.append(dep_delay_min)
            passengers_sum += int(passengers.sum())
            distance_sum += float(distance_km.sum())

            written += n

    all_dep_delay = np.concatenate(dep_delay_chunks)
    return {
        "n_flights": written,
        "airport_traffic_counts": airport_traffic_counts,
        "passengers_sum": passengers_sum,
        "distance_sum": distance_sum,
        "dep_delay_mean": float(all_dep_delay.mean()),
        "dep_delay_median": float(np.median(all_dep_delay)),
    }


def print_summary(n_days, fact_summary, airport_codes, airport_names):
    print()
    print("=== generate_data.py summary ===")
    print(f"dim_date:     {n_days} rows  ({START_DATE.isoformat()} .. {END_DATE.isoformat()})")
    print(f"dim_airline:  {N_AIRLINES} rows")
    print(f"dim_aircraft: {N_AIRCRAFT} rows")
    print(f"dim_airport:  {N_AIRPORTS} rows")
    print(f"fact_flights: {fact_summary['n_flights']} rows")
    print()
    print(f"total passengers:      {fact_summary['passengers_sum']:,}")
    print(f"total distance (km):   {fact_summary['distance_sum']:,.2f}")
    print(f"dep_delay_min mean:    {fact_summary['dep_delay_mean']:.2f}")
    print(f"dep_delay_min median:  {fact_summary['dep_delay_median']:.2f}")
    print()
    counts = fact_summary["airport_traffic_counts"]
    top5 = np.argsort(counts)[::-1][:5]
    print("top-5 airports by traffic:")
    for airport_id in top5:
        print(f"  {airport_codes[airport_id - 1]}  {airport_names[airport_id - 1]:<40s}  {counts[airport_id]:,} flights")
    print()


def main():
    n_flights = DEFAULT_N_FLIGHTS
    if len(sys.argv) > 1:
        # Smoke-testing hook only (e.g. `generate_data.py --rows 50000`) --
        # the seed is NEVER configurable, so full 10M runs stay reproducible.
        if sys.argv[1] == "--rows":
            n_flights = int(sys.argv[2])
        else:
            print("usage: generate_data.py [--rows N]", file=sys.stderr)
            sys.exit(1)

    os.makedirs(DATA_DIR, exist_ok=True)
    t0 = time.time()
    rng = np.random.default_rng(RNG_SEED)

    n_days, day_offset_by_date_id, month_by_date_id, date_prob = generate_dim_date()
    market_share_prob = generate_dim_airline(rng)
    seat_capacity, dist_min, dist_max, burn_rate = generate_dim_aircraft(rng)
    airport_traffic_prob, hub_delay_multiplier, airport_codes, airport_names = generate_dim_airport(rng)

    fact_summary = generate_fact_flights(
        rng, n_flights, n_days, day_offset_by_date_id, month_by_date_id, date_prob,
        market_share_prob, seat_capacity, dist_min, dist_max, burn_rate,
        airport_traffic_prob, hub_delay_multiplier,
    )

    print_summary(n_days, fact_summary, airport_codes, airport_names)
    print(f"done in {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
