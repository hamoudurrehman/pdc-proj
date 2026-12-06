#!/usr/bin/env python3
"""Compare the integrated kernels on identical inputs; keep every measured run.

Example: python3 scripts/benchmark.py --graph /tmp/pdc.graph --queries /tmp/pdc.queries \
    --threads 1,2,4,8 --deltas auto --output results/tuning.csv
--deltas auto scales the sweep to the graph's largest weight (see pdc_common.py).
The first case is verified against Dijkstra/BFS; every run of every later case
is checked against those saved distances. A configuration that exceeds
--timeout is recorded as timed out ("t.o.") and the sweep continues.
No Python packages required.
"""
import argparse
import csv
import hashlib
import itertools
import json
import os
import pathlib
import platform
import subprocess
import time

from pdc_common import ExpectedCache, parse_deltas


def integers(text):
    return [int(x) for x in text.split(",")]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=pathlib.Path, default=pathlib.Path("build/ppsp"))
    parser.add_argument("--graph", type=pathlib.Path, required=True)
    parser.add_argument("--queries", type=pathlib.Path, required=True)
    parser.add_argument("--format", choices=["edge", "dimacs", "snap"], default="edge")
    parser.add_argument("--baseline", choices=["auto", "bidijkstra", "bfs"], default="auto")
    parser.add_argument("--unit", action="store_true")
    parser.add_argument("--algorithms", default="bidijkstra,bids,balanced,inter,adaptive")
    parser.add_argument("--threads", type=integers, default=[1, 2, 4, 8])
    parser.add_argument("--deltas", default="auto", help="Comma-separated list, or auto (scaled to max weight)")
    parser.add_argument("--thresholds", type=integers, default=[2048])
    parser.add_argument("--caps", type=integers, default=[20000])
    parser.add_argument("--schedules", default="dynamic")
    parser.add_argument("--batch-kernels", default="bids", help="Comma-separated bids,balanced; combine C1 and C3")
    parser.add_argument("--simd", default="auto", help="Comma-separated auto,scalar,avx2")
    parser.add_argument("--repeat", type=int, default=5)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--output", type=pathlib.Path, required=True)
    args = parser.parse_args()
    if args.repeat < 1 or args.warmup < 0:
        parser.error("Invalid repetition counts")
    args.deltas = parse_deltas(args.deltas, args.graph, args.unit)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env.setdefault("OMP_DYNAMIC", "FALSE")
    env.setdefault("OMP_PROC_BIND", "spread")
    env.setdefault("OMP_PLACES", "cores")
    # A separate serial baseline always computes the same batch of distances.
    baseline_name = args.baseline
    if baseline_name == "auto":
        baseline_name = "bfs" if args.unit or set(args.algorithms.split(",")) <= {"bfs", "msbfs", "bitbfs"} else "bidijkstra"
    algorithms = list(dict.fromkeys([baseline_name, *args.algorithms.split(",")]))
    records = []
    baseline = None
    expected = None
    fields = ["algorithm", "batch_kernel", "threads", "delta", "threshold", "work_cap", "schedule", "simd", "avx2",
              "run", "seconds", "edges_scanned", "vertices_expanded", "rounds", "parallel_rounds", "deferred_queries"]
    oracle = ExpectedCache()
    with args.output.open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        for algorithm in algorithms:
            sequential = algorithm in ["dijkstra", "bidijkstra", "serial", "bfs"]
            weighted_parallel = algorithm in ["et", "bids", "balanced", "intra", "adaptive"] or (
                algorithm == "inter" and "balanced" in args.batch_kernels.split(","))
            bit = algorithm in ["msbfs", "bitbfs"]
            cases = itertools.product(
                [1] if sequential else args.threads,
                args.deltas if weighted_parallel else [args.deltas[0]],
                args.thresholds if weighted_parallel or bit else [args.thresholds[0]],
                args.caps if algorithm == "adaptive" else [args.caps[0]],
                args.schedules.split(",") if algorithm in ["inter", "adaptive"] else ["dynamic"],
                args.simd.split(",") if bit else ["scalar"],
                args.batch_kernels.split(",") if algorithm in ["inter", "intra", "adaptive"] else ["bids"],
            )
            for threads, delta, threshold, cap, schedule, simd, batch_kernel in cases:
                command = [str(args.binary.resolve()), "--graph", str(args.graph), "--queries", str(args.queries),
                           "--format", args.format, "--algorithm", algorithm, "--threads", str(threads),
                           "--delta", str(delta), "--threshold", str(threshold), "--work-cap", str(cap),
                           "--schedule", schedule, "--batch-kernel", batch_kernel, "--simd", simd, "--repeat", str(args.repeat),
                           "--warmup", str(args.warmup), *oracle.flags(), "--json"]
                if args.unit:
                    command.append("--unit")
                try:
                    process = subprocess.run(command, text=True, capture_output=True, env=env, timeout=args.timeout)
                except subprocess.TimeoutExpired:
                    records.append(dict(algorithm=algorithm, batch_kernel=batch_kernel, threads=threads, delta=delta,
                                        threshold=threshold, work_cap=cap, schedule=schedule, simd=simd, timed_out=True,
                                        timeout_seconds=args.timeout, median_seconds=None, seconds=[], stats=[],
                                        command=command))
                    print(f"{algorithm:11} kernel={batch_kernel:8} p={threads:<2} delta={delta:<5} threshold={threshold:<6} "
                          f"cap={cap:<7} t.o. (over {args.timeout}s)", flush=True)
                    continue
                if process.returncode:
                    raise RuntimeError(f"Benchmark failed: {command}\n{process.stderr}")
                result = json.loads(process.stdout)
                if expected is None:
                    expected = result["distances"]
                    oracle.record(expected)
                if result["distances"] != expected:
                    raise RuntimeError("Cross-algorithm correctness mismatch")
                if baseline is None and algorithm == baseline_name:
                    baseline = result["median_seconds"]
                for i, seconds in enumerate(result["seconds"]):
                    writer.writerow(dict(algorithm=algorithm, batch_kernel=batch_kernel, threads=threads, delta=delta, threshold=threshold,
                                         work_cap=cap, schedule=schedule, simd=simd, avx2=result["avx2"],
                                         run=i, seconds=seconds, **result["stats"][i]))
                file.flush()
                result.pop("distances")
                result["command"] = command
                result["simd"] = simd
                result["baseline_algorithm"] = baseline_name
                result["speedup_vs_reference"] = baseline / result["median_seconds"] if baseline and result["median_seconds"] else None
                result["relative_efficiency_vs_reference"] = result["speedup_vs_reference"] / threads if result["speedup_vs_reference"] else None
                result["queries_per_second"] = result["queries"] / result["median_seconds"] if result["median_seconds"] else 0
                records.append(result)
                speedup = baseline / result["median_seconds"] if baseline and result["median_seconds"] else 0
                print(f"{algorithm:11} kernel={batch_kernel:8} p={threads:<2} delta={delta:<5} threshold={threshold:<6} cap={cap:<7} "
                      f"{result['median_seconds']:.6f}s speedup_vs_{baseline_name}={speedup:.2f}x", flush=True)
    oracle.close()
    # Separate algorithmic gains from scaling the SAME algorithm on more workers.
    def key(record):
        return tuple(record[k] for k in ["algorithm", "batch_kernel", "delta", "threshold", "work_cap", "schedule", "simd"])
    one_thread = {key(r): r["median_seconds"] for r in records if r["threads"] == 1 and r["median_seconds"]}
    for record in records:
        if key(record) in one_thread and record["median_seconds"]:
            record["thread_speedup"] = one_thread[key(record)] / record["median_seconds"]
            record["thread_efficiency"] = record["thread_speedup"] / record["threads"]
    def digest(path):
        sha = hashlib.sha256()
        with pathlib.Path(path).open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                sha.update(block)
        return sha.hexdigest()
    metadata = dict(platform=platform.platform(), processor=platform.processor(), logical_cpus=os.cpu_count(),
                    omp_environment={k: env[k] for k in ["OMP_DYNAMIC", "OMP_PROC_BIND", "OMP_PLACES"]},
                    timestamp_utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    deltas=args.deltas, graph=str(args.graph.resolve()), queries=str(args.queries.resolve()),
                    graph_sha256=digest(args.graph), queries_sha256=digest(args.queries),
                    binary_sha256=digest(args.binary), baseline_algorithm=baseline_name,
                    timing_scope="search plus resets/scheduling/scratch growth; excludes initial workspace allocation and I/O",
                    records=records)
    cpuinfo = pathlib.Path("/proc/cpuinfo")
    if cpuinfo.exists():
        metadata["cpu_model"] = next((line.split(":", 1)[1].strip() for line in cpuinfo.read_text().splitlines()
                                      if line.startswith("model name")), "unknown")
    args.output.with_suffix(".json").write_text(json.dumps(metadata, indent=2) + "\n")
    finished = [r for r in records if r["median_seconds"]]
    if not finished:
        raise SystemExit("Every configuration timed out")
    fastest = min(finished, key=lambda r: r["median_seconds"])
    print(f"Fastest measured: {fastest['algorithm']}, kernel={fastest['batch_kernel']}, threads={fastest['threads']}, "
          f"median={fastest['median_seconds']:.6f}s; raw runs: {args.output}")


if __name__ == "__main__":
    main()
