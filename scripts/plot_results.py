#!/usr/bin/env python3
"""Figures and summary tables for the report, from our own measured results.

    python3 scripts/plot_results.py experiments results/m1/lj
        E1-E5 figures for one run of run_experiments.py -> results/m1/lj/plots/
    python3 scripts/plot_results.py machines results/m1/rmat18 results/m2/rmat18 \
        results/m3/rmat18 --output results/plots
        BiDS thread scaling on each machine (proposal E1, "repeated on all three")
    python3 scripts/plot_results.py orionet results/orionet/lj --output results/orionet/lj/plots
        Like-for-like ratios from scripts/run_orionet_comparison.py

Every figure has a matching CSV (the numbers behind it) in the same folder.
Times are medians of the timed runs. "Best Delta" means the fastest Delta of
the sweep at that thread count, as stated in each title. Needs matplotlib
(`python3 -m pip install --user matplotlib` if it is missing).
"""
import argparse
import csv
import json
import pathlib
import statistics
import sys

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FixedLocator, FuncFormatter, NullLocator
except ImportError:
    sys.exit("matplotlib is required: python3 -m pip install --user matplotlib")

# Validated categorical order (light surface); an entity keeps its colour in
# every figure. Consecutive slots are used together so adjacent pairs stay
# distinguishable for colour-vision deficiencies.
SLOT = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
COLOR = {"et": SLOT[0], "bids": SLOT[1], "balanced": SLOT[2], "inter": SLOT[3], "intra": SLOT[4],
         "adaptive": SLOT[5], "msbfs": SLOT[6], "bitbfs": SLOT[7]}
LABEL = {"et": "ET (paper)", "bids": "BiDS (paper)", "balanced": "C1 balanced", "inter": "across queries",
         "intra": "inside queries", "adaptive": "C3 adaptive", "msbfs": "one-way MS-BFS",
         "bitbfs": "C2 bit-parallel BiBFS", "bidijkstra": "sequential BiDijkstra",
         "serial": "serial batch", "bfs": "sequential BFS"}
TEXT, MUTED, GRID, SURFACE = "#191919", "#666666", "#e6e6e6", "#ffffff"
# Ordered quantities (thread counts, thresholds) use one-hue ramps, light to
# dark, never the categorical slots that identify algorithms.
RAMP = ["#84b9f3", "#519ced", "#257de0", "#1b64be", "#0f4a96", "#0e3d7e"]
COMPARISON = {"early-termination": "ET", "bids": "BiDS", "c1-balanced-vs-bids": "C1 vs BiDS",
              "batch": "batch", "c2-batch-bfs": "C2 vs batch"}
WORKLOAD_ORDER = ["p01", "p50", "p99", "batch64", "unit-batch64"]


def ramp(count):
    """count evenly spaced steps of the ramp (ordinal colours)."""
    if count <= 1:
        return [RAMP[2]]
    return [RAMP[round(i * (len(RAMP) - 1) / (count - 1))] for i in range(count)]


def plain_log(ax, axis="y"):
    """Log scale with plain tick labels (20, 50, 100 rather than 2x10^1)."""
    target = ax.yaxis if axis == "y" else ax.xaxis
    formatter = FuncFormatter(lambda v, _: f"{v:g}")
    target.set_major_formatter(formatter)
    target.set_minor_formatter(formatter)


def legend_below(fig, ax, columns):
    handles, labels = ax.get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncol=columns, fontsize=8, bbox_to_anchor=(0.5, 0))

plt.rcParams.update({
    "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
    "axes.edgecolor": MUTED, "axes.labelcolor": TEXT, "text.color": TEXT,
    "xtick.color": MUTED, "ytick.color": MUTED, "axes.grid": True, "grid.color": GRID,
    "grid.linewidth": 0.8, "axes.spines.top": False, "axes.spines.right": False,
    "font.size": 9, "axes.titlesize": 10, "legend.frameon": False, "lines.linewidth": 2,
    "lines.markersize": 6,
})


def load(path):
    """JSON results with timed-out configurations ("t.o.") left out of records."""
    path = pathlib.Path(path)
    if not path.exists():
        return None
    data = json.loads(path.read_text())
    if isinstance(data, dict) and "records" in data:
        data["timed_out_records"] = [r for r in data["records"] if not r.get("median_seconds")]
        data["records"] = [r for r in data["records"] if r.get("median_seconds")]
    return data


def write_table(path, rows):
    if not rows:
        return
    fields = list(dict.fromkeys(key for row in rows for key in row))  # rows may differ (t.o.)
    with pathlib.Path(path).open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, restval="")
        writer.writeheader()
        writer.writerows(rows)


def best_by_threads(records, algorithm, **match):
    """Fastest record per thread count among those matching algorithm and fields."""
    best = {}
    for r in records:
        if r["algorithm"] != algorithm or any(r.get(k) != v for k, v in match.items()):
            continue
        t = r["threads"]
        if t not in best or r["median_seconds"] < best[t]["median_seconds"]:
            best[t] = r
    return dict(sorted(best.items()))


def thread_axis(ax, threads):
    ax.set_xscale("log", base=2)
    ax.xaxis.set_major_locator(FixedLocator(threads))
    ax.xaxis.set_minor_locator(NullLocator())
    ax.set_xticklabels([str(t) for t in threads])
    ax.set_xlabel("threads")


def end_label(ax, x, y, text, color):
    """Direct label at a line's last point (identity is never colour alone)."""
    ax.annotate(text, (x, y), xytext=(5, 0), textcoords="offset points", va="center",
                fontsize=8, color=TEXT)
    ax.plot([x], [y], marker="o", color=color, markeredgecolor=SURFACE, markeredgewidth=1.5)


def save(fig, path, bottom=0.0):
    fig.tight_layout(rect=(0, bottom, 1, 1))
    fig.savefig(path, dpi=200)
    plt.close(fig)
    print(f"wrote {path}")


def plot_e1_e2(folder, out):
    rows = []
    for label in ["p01", "p50", "p99"]:
        data = load(folder / f"E1-E2-{label}.json")
        if not data:
            continue
        records = data["records"]
        baseline = next((r for r in records if r["algorithm"] == data["baseline_algorithm"]), None)
        algorithms = [a for a in ["et", "bids", "balanced"] if any(r["algorithm"] == a for r in records)]
        threads = sorted({r["threads"] for r in records if r["algorithm"] in algorithms})
        fig, axes = plt.subplots(1, 3, figsize=(10, 3.2))
        for algorithm in algorithms:
            best = best_by_threads(records, algorithm)
            xs = list(best)
            ms = [best[t]["median_seconds"] * 1e3 for t in xs]
            base = baseline["median_seconds"] if baseline else float("nan")  # nan: baseline timed out
            speedup = [base / best[t]["median_seconds"] for t in xs]
            efficiency = [s / t for s, t in zip(speedup, xs)]
            for ax, ys in zip(axes, [ms, speedup, efficiency]):
                ax.plot(xs, ys, color=COLOR[algorithm], marker="o", label=LABEL[algorithm])
            end_label(axes[1], xs[-1], speedup[-1], LABEL[algorithm], COLOR[algorithm])
            for t, m, s, e in zip(xs, ms, speedup, efficiency):
                rows.append(dict(percentile=label, algorithm=algorithm, threads=t, best_delta=best[t]["delta"],
                                 median_ms=round(m, 3), speedup_vs_sequential=round(s, 3), efficiency=round(e, 3),
                                 edges_scanned=best[t]["stats"][0]["edges_scanned"]))
        if baseline:
            axes[0].axhline(baseline["median_seconds"] * 1e3, color=MUTED, linestyle="--", linewidth=1.5,
                            label=LABEL.get(baseline["algorithm"], baseline["algorithm"]) + " (1 thread)")
            rows.append(dict(percentile=label, algorithm=baseline["algorithm"], threads=1, best_delta="",
                             median_ms=round(baseline["median_seconds"] * 1e3, 3), speedup_vs_sequential=1,
                             efficiency=1, edges_scanned=baseline["stats"][0]["edges_scanned"]))
        axes[1].axhline(1, color=MUTED, linewidth=1)
        axes[0].set_ylabel("median time per query set (ms)")
        axes[0].set_yscale("log")
        plain_log(axes[0])
        axes[1].set_ylabel("speedup vs sequential BiDijkstra")
        axes[2].set_ylabel("efficiency S / P")
        for ax in axes:
            thread_axis(ax, threads)
        legend_below(fig, axes[0], 4)
        fig.suptitle(f"E1/E2 thread scaling, {label} queries (best Delta per thread count)", fontsize=10)
        save(fig, out / f"E1-E2-{label}.png", bottom=0.08)
    write_table(out / "E1-E2.csv", rows)
    # E2 work: edges relaxed is machine-independent (C1's primary metric).
    work = [r for r in rows if r["algorithm"] in ["bids", "balanced"] and r["threads"] == 1]
    if work:
        percentiles = sorted({r["percentile"] for r in work})
        fig, ax = plt.subplots(figsize=(5, 3.2))
        width = 0.38
        for i, algorithm in enumerate(["bids", "balanced"]):
            values = [next((r["edges_scanned"] for r in work if r["percentile"] == p and r["algorithm"] == algorithm), 0)
                      for p in percentiles]
            positions = [j + (i - 0.5) * (width + 0.02) for j in range(len(percentiles))]
            ax.bar(positions, values, width, color=COLOR[algorithm], label=LABEL[algorithm])
        ax.set_xticks(range(len(percentiles)))
        ax.set_xticklabels(percentiles)
        ax.set_xlabel("query distance percentile")
        ax.set_ylabel("edges scanned (1 thread)")
        ax.set_yscale("log")
        ax.legend(fontsize=8, loc="upper left")
        ax.set_ylim(top=ax.get_ylim()[1] * 8)  # headroom so the legend clears the bars
        ax.set_title("E2: work done by BiDS and C1 (fewer is better)")
        save(fig, out / "E2-work.png")


def plot_e3(folder, out):
    rows = []
    sizes = [s for s in [32, 64, 256] if (folder / f"E3-batch{s}.json").exists()]
    if not sizes:
        return
    fig, axes = plt.subplots(1, len(sizes), figsize=(3.6 * len(sizes), 3.2), squeeze=False)
    for ax, size in zip(axes[0], sizes):
        data = load(folder / f"E3-batch{size}.json")
        records = data["records"]
        baseline = next((r for r in records if r["algorithm"] == "bfs"), None)
        threads = sorted({r["threads"] for r in records if r["algorithm"] != "bfs"})
        for algorithm in ["msbfs", "bitbfs"]:
            for simd, style in [("scalar", "--"), ("auto", "-")]:
                best = best_by_threads(records, algorithm, simd=simd)
                if not best:
                    continue
                used_avx2 = any(r["avx2"] for r in best.values())
                name = f"{LABEL[algorithm]}{' AVX2' if used_avx2 else ' scalar'}"
                xs = list(best)
                ms = [best[t]["median_seconds"] * 1e3 for t in xs]
                ax.plot(xs, ms, color=COLOR[algorithm], linestyle=style, marker="o", label=name)
                for t, m in zip(xs, ms):
                    rows.append(dict(batch=size, algorithm=algorithm, simd="avx2" if used_avx2 else "scalar",
                                     threads=t, median_ms=round(m, 3),
                                     speedup_vs_sequential_bfs=round(baseline["median_seconds"] * 1e3 / m, 3) if baseline else ""))
        if baseline:
            ax.axhline(baseline["median_seconds"] * 1e3, color=MUTED, linestyle=":", linewidth=1.5,
                       label="sequential BFS, one query at a time")
            rows.append(dict(batch=size, algorithm="bfs", simd="scalar", threads=1,
                             median_ms=round(baseline["median_seconds"] * 1e3, 3), speedup_vs_sequential_bfs=1))
        ax.set_yscale("log")
        plain_log(ax)
        ax.set_ylabel("median batch time (ms)")
        ax.set_title(f"batch of {size} queries")
        thread_axis(ax, threads)
    legend_below(fig, axes[0][0], 3)
    fig.suptitle("E3: C2 bidirectional bit-parallel BFS vs one-way MS-BFS (dashed = scalar build)", fontsize=10)
    save(fig, out / "E3-batches.png", bottom=0.14)
    write_table(out / "E3.csv", rows)


def plot_e4(folder, out):
    fixed, adaptive = load(folder / "E4-fixed.json"), load(folder / "E4-adaptive.json")
    if not fixed or not adaptive:
        return
    records = fixed["records"] + adaptive["records"]
    queries = records[0]["queries"]
    rows = []
    fig, axes = plt.subplots(1, 2, figsize=(9, 3.4))
    ax = axes[0]
    threads = sorted({r["threads"] for r in records if r["algorithm"] != "serial"})
    for algorithm in ["inter", "intra", "adaptive"]:
        best = best_by_threads(records, algorithm)
        xs = list(best)
        qps = [queries / best[t]["median_seconds"] for t in xs]
        ax.plot(xs, qps, color=COLOR[algorithm], marker="o", label=LABEL[algorithm])
        end_label(ax, xs[-1], qps[-1], LABEL[algorithm], COLOR[algorithm])
        for t, q in zip(xs, qps):
            r = best[t]
            rows.append(dict(policy=algorithm, threads=t, kernel=r["batch_kernel"], schedule=r["schedule"],
                             threshold=r["threshold"], work_cap=r["work_cap"], queries_per_second=round(q, 2)))
    serial = next((r for r in records if r["algorithm"] == "serial"), None)
    if serial:
        ax.axhline(queries / serial["median_seconds"], color=MUTED, linestyle="--", linewidth=1.5,
                   label="serial batch (1 thread)")
        rows.append(dict(policy="serial", threads=1, kernel=serial["batch_kernel"], schedule="", threshold="",
                         work_cap="", queries_per_second=round(queries / serial["median_seconds"], 2)))
    ax.set_ylabel("queries per second")
    ax.set_title(f"E4: batch of {queries} queries (best setting per thread count)")
    thread_axis(ax, threads)
    legend_below(fig, ax, 4)
    # Schedules and threshold T for C3 at the largest thread count.
    ax = axes[1]
    top = max(threads)
    at_top = [r for r in adaptive["records"] if r["threads"] == top]
    thresholds = sorted({r["threshold"] for r in at_top})
    schedules = [s for s in ["static", "dynamic", "guided"] if any(r["schedule"] == s for r in at_top)]
    width = 0.8 / max(1, len(thresholds))
    for i, (threshold, color) in enumerate(zip(thresholds, ramp(len(thresholds)))):
        values = []
        for schedule in schedules:
            match = [r["median_seconds"] for r in at_top if r["schedule"] == schedule and r["threshold"] == threshold]
            values.append(queries / min(match) if match else 0)
        positions = [j + (i - (len(thresholds) - 1) / 2) * width for j in range(len(schedules))]
        ax.bar(positions, values, width - 0.03, color=color, label=f"T = {threshold}")
    ax.set_xticks(range(len(schedules)))
    ax.set_xticklabels(schedules)
    ax.set_xlabel("OpenMP schedule (across queries)")
    ax.set_ylabel("queries per second")
    ax.set_ylim(top=ax.get_ylim()[1] * 1.25)  # headroom for the legend
    ax.set_title(f"C3 adaptive at {top} threads")
    ax.legend(fontsize=8, ncol=len(thresholds), loc="upper center")
    save(fig, out / "E4-scheduling.png", bottom=0.08)
    write_table(out / "E4.csv", rows)


def plot_e5(folder, out):
    rows = []
    for algorithm in ["bids", "balanced", "adaptive", "bitbfs"]:
        path = folder / f"E5-{algorithm}.csv"
        if not path.exists():
            continue
        with path.open() as stream:
            data = list(csv.DictReader(stream))
        if not data:
            continue
        relax = sum(float(r["relaxation_seconds"]) for r in data)
        merge = sum(float(r["merge_seconds"]) for r in data)
        rounds = len(data)
        parallel = sum(r["parallel"] in ("1", "true") for r in data)
        edges = [int(r["frontier_edges"]) for r in data]
        rows.append(dict(algorithm=algorithm, rounds=rounds, parallel_rounds=parallel,
                         median_frontier_edges=statistics.median(edges), max_frontier_edges=max(edges),
                         relaxation_seconds=round(relax, 6), merge_seconds=round(merge, 6),
                         merge_share=round(merge / (relax + merge), 3) if relax + merge else 0))
    if not rows:
        return
    write_table(out / "E5.csv", rows)
    fig, axes = plt.subplots(1, 2, figsize=(9, 3.2))
    names = [LABEL[r["algorithm"]] for r in rows]
    axes[0].barh(names, [r["parallel_rounds"] / r["rounds"] if r["rounds"] else 0 for r in rows],
                 color=[COLOR[r["algorithm"]] for r in rows], height=0.6)
    axes[0].set_xlim(0, 1)
    axes[0].set_xlabel("share of rounds run in parallel (frontier above T)")
    axes[0].set_title("E5: how often the frontier is big enough")
    axes[1].barh(names, [r["merge_share"] for r in rows], color=[COLOR[r["algorithm"]] for r in rows], height=0.6)
    axes[1].set_xlim(0, 1)
    axes[1].set_xlabel("frontier-merge share of relax + merge time")
    axes[1].set_title("E5: merge overhead")
    for ax in axes:
        ax.invert_yaxis()
        ax.grid(axis="y", visible=False)
    save(fig, out / "E5-bottlenecks.png")


def experiments(args):
    folder = pathlib.Path(args.folder)
    out = pathlib.Path(args.output) if args.output else folder / "plots"
    out.mkdir(parents=True, exist_ok=True)
    for step in [plot_e1_e2, plot_e3, plot_e4, plot_e5]:
        step(folder, out)


def machines(args):
    out = pathlib.Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    fig, ax = plt.subplots(figsize=(5.5, 3.4))
    all_threads = set()
    for i, folder in enumerate(map(pathlib.Path, args.folders)):
        data = load(folder / f"E1-E2-{args.percentile}.json")
        if not data:
            print(f"skip {folder}: no E1-E2-{args.percentile}.json")
            continue
        machine = (folder / "machine.txt").read_text() if (folder / "machine.txt").exists() else ""
        cpu = next((line.split(":", 1)[1].strip() for line in machine.splitlines() if line.startswith("Model name")),
                   data.get("cpu_model", folder.name))
        name = f"{folder.parent.name}: {cpu}" if folder.parent.name else cpu
        baseline = next((r for r in data["records"] if r["algorithm"] == data["baseline_algorithm"]), None)
        if baseline is None:
            print(f"skip {folder}: sequential baseline timed out")
            continue
        best = best_by_threads(data["records"], args.algorithm)
        xs = list(best)
        speedup = [baseline["median_seconds"] / best[t]["median_seconds"] for t in xs]
        all_threads.update(xs)
        ax.plot(xs, speedup, color=SLOT[i % len(SLOT)], marker="o", label=name)
        for t, s in zip(xs, speedup):
            rows.append(dict(machine=folder.parent.name, cpu=cpu, algorithm=args.algorithm, threads=t,
                             speedup_vs_sequential=round(s, 3), efficiency=round(s / t, 3)))
    if not rows:
        sys.exit("No machine results found")
    ax.axhline(1, color=MUTED, linewidth=1)
    ax.set_ylabel("speedup vs sequential BiDijkstra")
    ax.set_title(f"E1: {LABEL[args.algorithm]} on each machine, {args.percentile} queries")
    thread_axis(ax, sorted(all_threads))
    ax.legend(fontsize=7)
    save(fig, out / f"machines-{args.algorithm}-{args.percentile}.png")
    write_table(out / f"machines-{args.algorithm}-{args.percentile}.csv", rows)


def orionet(args):
    folder = pathlib.Path(args.folder)
    out = pathlib.Path(args.output) if args.output else folder / "plots"
    out.mkdir(parents=True, exist_ok=True)
    rows = []
    for path in sorted(folder.glob("*.json")):
        data = load(path)
        for c in (data or {}).get("like_for_like", []):
            rows.append(dict(workload=path.stem, **c))
    write_table(out / "orionet-like-for-like-all.csv", rows)  # includes timed-out pairings
    rows = [r for r in rows if r.get("ratio_original_over_ours")]
    if not rows:
        sys.exit(f"No like_for_like comparisons in {folder}")
    write_table(out / "orionet-like-for-like.csv", rows)
    order = {w: i for i, w in enumerate(WORKLOAD_ORDER)}
    groups = sorted(dict.fromkeys((r["workload"], r["comparison"]) for r in rows),
                    key=lambda g: (order.get(g[0], len(order)), list(COMPARISON).index(g[1]) if g[1] in COMPARISON else 99))
    threads = sorted({r["threads"] for r in rows})
    colors = ramp(len(threads))
    fig, ax = plt.subplots(figsize=(max(6, 0.9 * len(groups) + 2), 3.6))
    width = 0.8 / len(threads)
    for i, t in enumerate(threads):
        values, positions, hatches = [], [], []
        for j, group in enumerate(groups):
            match = next((r for r in rows if (r["workload"], r["comparison"]) == group and r["threads"] == t), None)
            if match:
                values.append(match["ratio_original_over_ours"])
                positions.append(j + (i - (len(threads) - 1) / 2) * width)
                hatches.append("//" if match["uses_smt"] else "")
        bars = ax.bar(positions, values, width - 0.03, color=colors[i], label=f"{t} thread{'s' if t > 1 else ''}")
        for bar, hatch in zip(bars, hatches):
            bar.set_hatch(hatch)
            bar.set_edgecolor(SURFACE)
    ax.axhline(1, color=TEXT, linewidth=1)
    ax.set_yscale("log")
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}x"))
    ax.yaxis.set_minor_formatter(FuncFormatter(lambda v, _: ""))
    ax.set_xticks(range(len(groups)))
    ax.set_xticklabels([f"{w}\n{COMPARISON.get(c, c)}" for w, c in groups], fontsize=7)
    ax.set_ylabel("original time / our time\n(above 1x: ours faster)")
    ax.set_title("Same algorithm, same inputs, same machine: original Orionet vs ours (hatched = hyper-threads)")
    ax.legend(fontsize=8, loc="upper left")
    save(fig, out / "orionet-like-for-like.png")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("experiments", help="E1-E5 figures for one run_experiments.py output folder")
    p.add_argument("folder")
    p.add_argument("--output")
    p.set_defaults(func=experiments)
    p = sub.add_parser("machines", help="Compare E1 scaling across machines")
    p.add_argument("folders", nargs="+")
    p.add_argument("--output", required=True)
    p.add_argument("--algorithm", default="bids", choices=["et", "bids", "balanced"])
    p.add_argument("--percentile", default="p50", choices=["p01", "p50", "p99"])
    p.set_defaults(func=machines)
    p = sub.add_parser("orionet", help="Like-for-like Orionet comparison figure")
    p.add_argument("folder")
    p.add_argument("--output")
    p.set_defaults(func=orionet)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
