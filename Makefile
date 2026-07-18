# Makefile — orchestrates the full ClickHouse vs PostgreSQL benchmark.
# `make all` is the single entry point required to reproduce everything
# from a clean checkout with only Docker + Python installed.

COMPOSE := docker compose
VENV := .venv
PYTHON := $(VENV)/bin/python3

# All targets are phony: none of them correspond to a file with that exact
# name, so `make` should always run their recipe rather than skip it.
.PHONY: up wait-healthy venv generate load validate check-queries benchmark report down clean all

# File-based target (not phony): only reinstalls when requirements.txt
# changes, so `make all` doesn't re-run pip install on every invocation.
# This is what makes `make all` work on a machine with only Docker + Python
# installed -- no manual `pip install` step required.
venv: $(VENV)/bin/activate
$(VENV)/bin/activate: requirements.txt
	python3 -m venv $(VENV)
	$(VENV)/bin/pip install --upgrade pip -q
	$(VENV)/bin/pip install -r requirements.txt -q
	touch $(VENV)/bin/activate

# Start both DB containers and block until both healthchecks pass, so any
# target that talks to a DB never races a still-starting container.
up:
	$(COMPOSE) up -d
	$(MAKE) wait-healthy

# Poll `docker inspect` (not `docker compose ps`, whose health formatting
# differs across versions) every 2s for up to 2 minutes.
wait-healthy:
	@echo "Waiting for postgres and clickhouse healthchecks..."
	@for i in $$(seq 1 60); do \
		pg_status=$$(docker inspect -f '{{.State.Health.Status}}' bench_postgres 2>/dev/null); \
		ch_status=$$(docker inspect -f '{{.State.Health.Status}}' bench_clickhouse 2>/dev/null); \
		if [ "$$pg_status" = "healthy" ] && [ "$$ch_status" = "healthy" ]; then \
			echo "Both containers healthy."; \
			exit 0; \
		fi; \
		sleep 2; \
	done; \
	echo "Timed out waiting for containers to become healthy:" >&2; \
	$(COMPOSE) ps; \
	exit 1

# Deterministic data generation (Phase 2) — no DB needed, writes CSVs to data/.
generate: venv
	$(PYTHON) scripts/generate_data.py

# Load the same CSVs into both DBs (Phase 3) — needs both containers healthy.
# load_times.csv is removed first so re-running `make load` doesn't silently
# accumulate duplicate rows from earlier runs (the loaders themselves append,
# since within one run postgres's rows and clickhouse's rows share the file).
load: up venv
	rm -f results/load_times.csv
	$(PYTHON) scripts/load_postgres.py
	$(PYTHON) scripts/load_clickhouse.py

# Cross-DB row/aggregate comparison (Phase 3) — needs both containers healthy.
validate: up venv
	$(PYTHON) scripts/validate.py

# Query-catalog correctness gate (Phase 4): every qN_pg.sql/qN_ch.sql pair
# must return the same result set. Not part of `all` (it's a one-time proof
# the catalog is correct, re-run by hand after editing a query), but kept as
# its own target so it's a one-liner to re-check.
check-queries: up venv
	$(PYTHON) scripts/check_queries.py

# Timed query runs (Phase 5) — benchmark.py itself stops/starts each DB
# container in turn for isolation; `up` here just establishes the baseline.
benchmark: up venv
	$(PYTHON) scripts/benchmark.py

# Aggregates results/raw_timings.csv into tables + charts (Phase 6) — no DB
# needed, reads the CSV produced by `make benchmark`.
report: venv
	$(PYTHON) scripts/report.py

# Stop containers, keep data volumes.
down:
	$(COMPOSE) down

# Stop containers AND remove volumes + generated CSVs, for a true clean-slate run.
clean:
	$(COMPOSE) down -v
	rm -rf data/*.csv

all: up generate load validate benchmark report
