#!/usr/bin/env python3
# report.py — Phase 6: turns results/raw_timings.csv alone into the
# results table and charts pasted into REPORT.md. Deliberately touches
# neither database -- `make report` must be re-runnable from the CSV with
# both containers stopped (that's what Phase 6's verification checks).
import csv
import os
import re

import matplotlib
matplotlib.use("Agg")  # headless: no display available when run via `make report`
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import Patch

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW_TIMINGS_PATH = os.path.join(REPO_ROOT, "results", "raw_timings.csv")
RESULTS_DIR = os.path.join(REPO_ROOT, "results")
RESULTS_TABLE_PATH = os.path.join(RESULTS_DIR, "results_table.md")

# Categorical pair validated with the dataviz skill's palette validator
# (scripts/validate_palette.js "#2a78d6,#008300" --mode light -- all checks
# pass; CVD tritan ΔE 7.6 sits in the "legal with secondary encoding" band,
# which is why every chart below also value-labels the bars rather than
# relying on color alone).
PG_COLOR = "#2a78d6"
CH_COLOR = "#008300"
GRID_COLOR = "#e1e0d9"
MUTED_TEXT = "#52514e"


def load_timings():
    with open(RAW_TIMINGS_PATH) as f:
        rows = list(csv.DictReader(f))
    data = {}  # (db, query) -> {"cold": float, "warm": [float, ...]}
    for r in rows:
        key = (r["db"], r["query"])
        entry = data.setdefault(key, {"cold": None, "warm": []})
        if r["run_type"] == "cold":
            entry["cold"] = float(r["seconds"])
        else:
            entry["warm"].append(float(r["seconds"]))
    return data


def discover_query_ids(data):
    ids = sorted({int(m.group(1)) for (_, q) in data for m in [re.match(r"q(\d+)", q)] if m})
    return ids


def compute_stats(data, query_ids):
    stats = {}
    for qid in query_ids:
        q = f"q{qid}"
        pg_warm = np.array(data[("postgres", q)]["warm"])
        ch_warm = np.array(data[("clickhouse", q)]["warm"])
        pg_median = float(np.median(pg_warm))
        ch_median = float(np.median(ch_warm))
        stats[q] = {
            "pg_cold": data[("postgres", q)]["cold"],
            "pg_median": pg_median,
            "pg_min": float(pg_warm.min()),
            "pg_max": float(pg_warm.max()),
            "ch_cold": data[("clickhouse", q)]["cold"],
            "ch_median": ch_median,
            "ch_min": float(ch_warm.min()),
            "ch_max": float(ch_warm.max()),
            # >1 -> ClickHouse faster (Postgres takes longer); <1 -> Postgres faster
            "speedup_ch_vs_pg": pg_median / ch_median,
        }
    return stats


# -----------------------------------------------------------------------
# markdown results table
# -----------------------------------------------------------------------
def write_results_table(stats, query_ids):
    lines = [
        "| Query | PG median (s) | PG min | PG max | PG cold | CH median (s) | CH min | CH max | CH cold | Faster | Speedup |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for qid in query_ids:
        q = f"q{qid}"
        s = stats[q]
        faster = "ClickHouse" if s["speedup_ch_vs_pg"] >= 1 else "PostgreSQL"
        factor = s["speedup_ch_vs_pg"] if s["speedup_ch_vs_pg"] >= 1 else 1 / s["speedup_ch_vs_pg"]
        lines.append(
            f"| {q.upper()} | {s['pg_median']:.4f} | {s['pg_min']:.4f} | {s['pg_max']:.4f} | {s['pg_cold']:.4f} "
            f"| {s['ch_median']:.4f} | {s['ch_min']:.4f} | {s['ch_max']:.4f} | {s['ch_cold']:.4f} "
            f"| {faster} | {factor:.1f}x |"
        )
    with open(RESULTS_TABLE_PATH, "w") as f:
        f.write("\n".join(lines) + "\n")
    print(f"wrote {RESULTS_TABLE_PATH}")


# -----------------------------------------------------------------------
# shared chart chrome
# -----------------------------------------------------------------------
def style_axes(ax):
    ax.grid(axis="y", which="major", color=GRID_COLOR, linewidth=0.8, zorder=0)
    ax.set_axisbelow(True)
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)


def label_bars(ax, bars, fmt="{:.3f}", **kwargs):
    for b in bars:
        h = b.get_height()
        ax.annotate(fmt.format(h), (b.get_x() + b.get_width() / 2, h),
                    textcoords="offset points", xytext=(0, 3),
                    ha="center", fontsize=7, color=MUTED_TEXT, **kwargs)


# -----------------------------------------------------------------------
# Chart 1: median warm latency per query, both DBs, log scale
# -----------------------------------------------------------------------
def chart_median_latency(stats, query_ids):
    queries = [f"q{q}" for q in query_ids]
    pg_vals = [stats[q]["pg_median"] for q in queries]
    ch_vals = [stats[q]["ch_median"] for q in queries]
    x = np.arange(len(queries))
    width = 0.35

    fig, ax = plt.subplots(figsize=(10, 6))
    bars_pg = ax.bar(x - width / 2, pg_vals, width, label="PostgreSQL", color=PG_COLOR)
    bars_ch = ax.bar(x + width / 2, ch_vals, width, label="ClickHouse", color=CH_COLOR)

    ax.set_yscale("log")
    ax.set_ylabel("Median warm latency, seconds (log scale)")
    ax.set_xlabel("Query")
    ax.set_title("Median warm-run latency per query (5 warm runs each)")
    ax.set_xticks(x)
    ax.set_xticklabels([q.upper() for q in queries])
    ax.legend(frameon=False)
    style_axes(ax)
    label_bars(ax, bars_pg)
    label_bars(ax, bars_ch)

    fig.tight_layout()
    path = os.path.join(RESULTS_DIR, "chart_median_latency.png")
    fig.savefig(path, dpi=150)
    plt.close(fig)
    print(f"wrote {path}")


# -----------------------------------------------------------------------
# Chart 2: speedup ratio (postgres_median / clickhouse_median), log scale
# -----------------------------------------------------------------------
def chart_speedup_ratio(stats, query_ids):
    queries = [f"q{q}" for q in query_ids]
    ratios = [stats[q]["speedup_ch_vs_pg"] for q in queries]
    colors = [CH_COLOR if r >= 1 else PG_COLOR for r in ratios]
    x = np.arange(len(queries))

    fig, ax = plt.subplots(figsize=(10, 6))
    bars = ax.bar(x, ratios, width=0.5, color=colors)

    ax.set_yscale("log")
    ax.axhline(1.0, color="#898781", linewidth=1)
    ax.set_ylabel("postgres_median / clickhouse_median (log scale)")
    ax.set_xlabel("Query")
    ax.set_title("Speedup ratio -- above the line: ClickHouse faster; below: PostgreSQL faster")
    ax.set_xticks(x)
    ax.set_xticklabels([q.upper() for q in queries])
    style_axes(ax)

    for b, r in zip(bars, ratios):
        label = f"{r:.1f}x CH" if r >= 1 else f"{1 / r:.1f}x PG"
        y = b.get_height()
        va, offset = ("bottom", 3) if r >= 1 else ("top", -3)
        ax.annotate(label, (b.get_x() + b.get_width() / 2, y),
                    textcoords="offset points", xytext=(0, offset),
                    ha="center", va=va, fontsize=8, color=MUTED_TEXT)

    legend_elems = [Patch(facecolor=CH_COLOR, label="ClickHouse faster"),
                    Patch(facecolor=PG_COLOR, label="PostgreSQL faster")]
    ax.legend(handles=legend_elems, frameon=False)

    fig.tight_layout()
    path = os.path.join(RESULTS_DIR, "chart_speedup_ratio.png")
    fig.savefig(path, dpi=150)
    plt.close(fig)
    print(f"wrote {path}")


# -----------------------------------------------------------------------
# Chart 3 (bonus): cold vs warm-median latency, both DBs, log scale.
# Cold bars use the same hue as their engine's warm bars but at reduced
# opacity -- an ordinal (same-hue) pairing rather than a 3rd/4th
# categorical color, per the dataviz skill's "color follows the entity"
# rule: cold/warm is a state of one series, not a new series.
# -----------------------------------------------------------------------
def chart_cold_vs_warm(stats, query_ids):
    queries = [f"q{q}" for q in query_ids]
    pg_cold = [stats[q]["pg_cold"] for q in queries]
    pg_warm = [stats[q]["pg_median"] for q in queries]
    ch_cold = [stats[q]["ch_cold"] for q in queries]
    ch_warm = [stats[q]["ch_median"] for q in queries]
    x = np.arange(len(queries))
    width = 0.2

    fig, ax = plt.subplots(figsize=(11, 6))
    ax.bar(x - 1.5 * width, pg_cold, width, color=PG_COLOR, alpha=0.45, label="PostgreSQL cold")
    ax.bar(x - 0.5 * width, pg_warm, width, color=PG_COLOR, label="PostgreSQL warm median")
    ax.bar(x + 0.5 * width, ch_cold, width, color=CH_COLOR, alpha=0.45, label="ClickHouse cold")
    ax.bar(x + 1.5 * width, ch_warm, width, color=CH_COLOR, label="ClickHouse warm median")

    ax.set_yscale("log")
    ax.set_ylabel("Latency, seconds (log scale)")
    ax.set_xlabel("Query")
    ax.set_title("Cold run vs warm-run median latency, per query")
    ax.set_xticks(x)
    ax.set_xticklabels([q.upper() for q in queries])
    ax.legend(frameon=False, ncol=2)
    style_axes(ax)

    fig.tight_layout()
    path = os.path.join(RESULTS_DIR, "chart_cold_vs_warm.png")
    fig.savefig(path, dpi=150)
    plt.close(fig)
    print(f"wrote {path}")


def main():
    data = load_timings()
    query_ids = discover_query_ids(data)
    stats = compute_stats(data, query_ids)

    write_results_table(stats, query_ids)
    chart_median_latency(stats, query_ids)
    chart_speedup_ratio(stats, query_ids)
    chart_cold_vs_warm(stats, query_ids)

    print("\nreport.py done -- regenerated purely from raw_timings.csv.")


if __name__ == "__main__":
    main()
