#!/usr/bin/env python3
"""Direct comparison of ORIGINAL Orionet kernels and C1/C2/C3 in one binary.

make orionet
python3 scripts/compare_orionet.py --graph /tmp/pdc-tune.graph \
    --queries /tmp/pdc-tune.queries --output results/orionet-weighted.json

Every case uses identical input weights/pairs, compiler flags and CPU affinity;
every distance is checked outside timing. Resets, scheduling, query partitioning
and scratch growth are timed; graph conversion and initial solver allocation are
excluded. Original Multi-BiDS is partitioned at <=31 distinct endpoints because
its unmodified processing mask is uint32. This is disclosed in every record.
The original kernels use uint32 labels, our code uses uint64. Tuning selections
are reported as the best measured configuration on this workload, not a claim
about arbitrary unseen datasets. No third-party Python packages required.

Fairness: summaries pair LIKE-FOR-LIKE algorithms (our et/bids against the
original et/bids, our batch methods against original Multi-BiDS), each with
its own best Delta from the same sweep. "best_any" (fastest of ours against
fastest original, possibly different algorithms) is kept for completeness
only. Thread counts above the physical core count are marked uses_smt.
Original kernels run with --upstream-range runtime-verified: inputs beyond
Orionet's static uint32 bound (paper weights on large graphs) are admitted
because every answer of every run is checked; records show the guard used.
--deltas auto scales the sweep to the graph's largest weight.
A setting that exceeds --timeout is recorded as timed out ("t.o.", as in the
paper's tables) and the sweep continues; summaries use completed settings.
"""
import argparse
import csv
import hashlib
import itertools
import json
import os
import pathlib
import platform
import random
import subprocess
import time

from pdc_common import ExpectedCache, parse_deltas

# (label, our algorithms, original algorithms): compared at equal thread counts.
LIKE_FOR_LIKE = [
    ("early-termination", ["et"], ["orionet-et"]),
    ("bids", ["bids"], ["orionet-bids"]),
    ("c1-balanced-vs-bids", ["balanced"], ["orionet-bids"]),
    # Batch: our best batch method against the original's best way to answer the
    # same batch (Multi-BiDS or its BiDS one query at a time, whichever is faster).
    ("batch", ["inter", "adaptive", "intra"], ["orionet-multi", "orionet-bids"]),
    ("c2-batch-bfs", ["bitbfs"], ["orionet-multi", "orionet-bids"]),
]


def digest(path):
    sha = hashlib.sha256()
    with pathlib.Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(block)
    return sha.hexdigest()


def cpu_order():
    allowed = sorted(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else list(range(os.cpu_count() or 1))
    cores = {}
    for cpu in allowed:
        directory = pathlib.Path(f"/sys/devices/system/cpu/cpu{cpu}/topology")
        try:
            key = ((directory / "physical_package_id").read_text().strip(), (directory / "core_id").read_text().strip())
        except OSError:
            key = ("0", str(cpu))
        cores.setdefault(key, []).append(cpu)
    # Prefer distinct physical cores before adding their SMT siblings.
    return [group[index] for index in range(max(map(len, cores.values())))
            for group in cores.values() if index < len(group)]


def physical_core_count():
    allowed = sorted(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else list(range(os.cpu_count() or 1))
    cores = set()
    for cpu in allowed:
        directory = pathlib.Path(f"/sys/devices/system/cpu/cpu{cpu}/topology")
        try:
            cores.add(((directory / "physical_package_id").read_text().strip(), (directory / "core_id").read_text().strip()))
        except OSError:
            cores.add(("0", str(cpu)))
    return len(cores)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=pathlib.Path, default=pathlib.Path("build/ppsp-orionet"))
    parser.add_argument("--graph", type=pathlib.Path, required=True)
    parser.add_argument("--queries", type=pathlib.Path, required=True)
    parser.add_argument("--format", choices=["edge", "dimacs", "snap"], default="edge")
    parser.add_argument("--unit", action="store_true")
    parser.add_argument("--threads", default="1,4,8")
    parser.add_argument("--deltas", default="auto", help="Comma-separated list, or auto (scaled to max weight)")
    parser.add_argument("--upstream-steps", default="delta")
    parser.add_argument("--algorithms", default="orionet-bids,orionet-multi,bids,balanced,inter,adaptive")
    parser.add_argument("--repeat", type=int, default=5)
    parser.add_argument("--warmup", type=int, default=1)
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--output", type=pathlib.Path, required=True)
    parser.add_argument("--resume", action="store_true", help="Reuse matching saved cases and extend the sweep")
    args = parser.parse_args()
    threads = [int(x) for x in args.threads.split(",")]
    deltas = parse_deltas(args.deltas, args.graph, args.unit)
    algorithms = list(dict.fromkeys(args.algorithms.split(",")))
    allowed = {"orionet-et", "orionet-bids", "orionet-multi", "bids", "et", "balanced", "inter", "adaptive", "intra", "bfs", "msbfs", "bitbfs"}
    if args.repeat < 1 or args.warmup < 0 or set(algorithms) - allowed or not any(a.startswith("orionet-") for a in algorithms):
        parser.error("Need valid algorithms, repetitions and at least one original Orionet mode")
    cpus = cpu_order()
    physical_cores = physical_core_count()
    if min(threads) < 1 or max(threads) > len(cpus):
        parser.error(f"Thread counts must fit the {len(cpus)} available logical CPUs")
    if min(deltas) < 1:
        parser.error("Deltas must be positive")
    env = dict(os.environ, OMP_DYNAMIC="FALSE", OMP_PROC_BIND="FALSE", OMP_MAX_ACTIVE_LEVELS="1")
    tasks = []
    for algorithm in algorithms:
        is_original = algorithm.startswith("orionet-")
        for workers, delta, step, simd in itertools.product(
                [1] if algorithm == "bfs" else threads,
                [deltas[0]] if algorithm in ["bfs", "msbfs", "bitbfs"] else deltas,
                args.upstream_steps.split(",") if is_original else ["delta"],
                ["scalar", "auto"] if algorithm in ["msbfs", "bitbfs"] else ["auto"]):
            tasks.append((algorithm, workers, delta, step, simd))
    random.Random(20261205).shuffle(tasks)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    records = []
    expected = None
    metadata = dict(complete=False, platform=platform.platform(), binary=str(args.binary.resolve()),
        binary_sha256=digest(args.binary), graph=str(args.graph.resolve()), graph_sha256=digest(args.graph),
        queries=str(args.queries.resolve()), queries_sha256=digest(args.queries), unit=args.unit,
        timestamp_utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        timing_scope="search + resets + query partitioning + scheduling; initial workspaces/CSR conversion/I/O excluded",
        deltas=deltas, physical_cores=physical_cores, logical_cpus=len(cpus),
        warmup_batches=args.warmup, repetitions=args.repeat,
        original_multi_source_limit=31, original_distance_bits=32, independent_distance_bits=64,
        omp_environment={k: env[k] for k in ["OMP_DYNAMIC", "OMP_PROC_BIND", "OMP_MAX_ACTIVE_LEVELS"]},
        records=records)
    cpuinfo = pathlib.Path("/proc/cpuinfo")
    if cpuinfo.exists():
        metadata["cpu_model"] = next((line.split(":", 1)[1].strip() for line in cpuinfo.read_text().splitlines()
            if line.startswith("model name")), "unknown")
    def case_key(record):
        return (record["algorithm"], record["threads"], record["delta"], record["upstream_step"], record["simd_mode"])
    completed = set()
    expected_digest = None
    oracle = ExpectedCache()
    if args.resume and args.output.exists():
        previous = json.loads(args.output.read_text())
        for key in ["binary_sha256", "graph_sha256", "queries_sha256", "unit", "omp_environment", "cpu_model"]:
            if previous.get(key) != metadata.get(key):
                parser.error(f"Cannot resume after changing {key}")
        for record in previous["records"]:
            if record.get("timed_out"):
                records.append(record)
                completed.add(case_key(record))
                continue
            if len(record["seconds"]) != args.repeat or len(record["command"]) == 0:
                parser.error("Cannot resume with different repetitions")
            if record["affinity_cpus"] != cpus[:record["threads"]]:
                parser.error("Cannot resume with different CPU affinity")
            record_warmup = record["command"][record["command"].index("--warmup") + 1]
            if int(record_warmup) != args.warmup:
                parser.error("Cannot resume with different warm-up count")
            if expected_digest is not None and record["distance_sha256"] != expected_digest:
                parser.error("Existing distances disagree")
            expected_digest = record["distance_sha256"]
            records.append(record)
            completed.add(case_key(record))
        print(f"Resuming {len(records)} saved cases", flush=True)
    for index, (algorithm, workers, delta, step, simd) in enumerate(tasks):
        if (algorithm, workers, delta, step, simd) in completed:
            continue
        command = [str(args.binary.resolve()), "--graph", str(args.graph), "--queries", str(args.queries),
            "--format", args.format, "--algorithm", algorithm, "--threads", str(workers), "--delta", str(delta),
            "--upstream-step", step, "--upstream-range", "runtime-verified",
            "--batch-kernel", "balanced", "--work-cap", "20000",
            "--repeat", str(args.repeat), "--warmup", str(args.warmup), "--simd", simd, *oracle.flags(), "--json"]
        if args.unit:
            command.append("--unit")
        affinity = cpus[:workers]
        if hasattr(os, "sched_setaffinity"):
            command = ["taskset", "-c", ",".join(map(str, affinity)), *command]
        try:
            process = subprocess.run(command, text=True, capture_output=True, env=dict(env, PARLAY_NUM_THREADS=str(workers)), timeout=args.timeout)
        except subprocess.TimeoutExpired:
            records.append(dict(algorithm=algorithm, threads=workers, delta=delta, upstream_step=step, simd_mode=simd,
                timed_out=True, timeout_seconds=args.timeout, median_seconds=None, seconds=[], upstream_partitions=0,
                affinity_cpus=affinity, command=command, distance_sha256=None))
            args.output.write_text(json.dumps(metadata, indent=2) + "\n")
            print(f"{index+1:2}/{len(tasks)} {algorithm:14} p={workers} delta={delta:<5} step={step:6} "
                  f"t.o. (over {args.timeout}s for {args.warmup}+{args.repeat} runs)", flush=True)
            continue
        if process.returncode:
            raise RuntimeError(f"Direct benchmark failed: {command}\n{process.stdout}\n{process.stderr}")
        record = json.loads(process.stdout)
        if not record["verified"]:
            raise RuntimeError("Original reference did not pass verification")
        if expected is None:
            expected = record["distances"]
            oracle.record(expected)
        if record["distances"] != expected:
            raise RuntimeError(f"Cross-implementation distance mismatch: {algorithm}")
        record["distance_sha256"] = hashlib.sha256(json.dumps(record.pop("distances")).encode()).hexdigest()
        if expected_digest is not None and record["distance_sha256"] != expected_digest:
            raise RuntimeError("Resumed cross-implementation distances disagree")
        expected_digest = record["distance_sha256"]
        record["affinity_cpus"] = affinity
        record["command"] = command
        record["simd_mode"] = simd
        records.append(record)
        args.output.write_text(json.dumps(metadata, indent=2) + "\n")
        print(f"{index+1:2}/{len(tasks)} {algorithm:14} p={workers} delta={delta:<5} step={step:6} "
              f"median={record['median_seconds']*1000:.3f}ms verified", flush=True)
    oracle.close()
    selection = [r for r in records if case_key(r) in set(tasks) and not r.get("timed_out")]
    metadata["timed_out"] = [dict(algorithm=r["algorithm"], threads=r["threads"], delta=r["delta"],
                                  timeout_seconds=r["timeout_seconds"]) for r in records if r.get("timed_out")]
    def fastest(names, workers):
        found = [r for r in selection if r["threads"] == workers and r["algorithm"] in names]
        return min(found, key=lambda r: r["median_seconds"]) if found else None
    comparisons = []
    for label, ours_names, original_names in LIKE_FOR_LIKE:
        for workers in threads:
            ours, original = fastest(ours_names, workers), fastest(original_names, workers)
            if not ours or not original:
                # Keep the pairing when one side only timed out: that is a result too.
                timed = lambda names: [r for r in records if r.get("timed_out") and r["threads"] == workers
                                       and r["algorithm"] in names]
                if (ours or timed(ours_names)) and (original or timed(original_names)):
                    comparisons.append(dict(comparison=label, threads=workers, uses_smt=workers > physical_cores,
                        our_algorithm=ours["algorithm"] if ours else "t.o.",
                        our_seconds=ours["median_seconds"] if ours else None,
                        original_algorithm=original["algorithm"] if original else "t.o.",
                        original_seconds=original["median_seconds"] if original else None,
                        ratio_original_over_ours=None,
                        note=("ours timed out at every Delta" if not ours else "original timed out at every Delta")
                             + f" (limit {args.timeout}s per setting)"))
                    print(f"{label:22} p={workers:<2} {comparisons[-1]['note']}", flush=True)
                continue
            comparisons.append(dict(comparison=label, threads=workers, uses_smt=workers > physical_cores,
                our_algorithm=ours["algorithm"], our_delta=ours["delta"], our_seconds=ours["median_seconds"],
                original_algorithm=original["algorithm"], original_delta=original["delta"],
                original_seconds=original["median_seconds"],
                ratio_original_over_ours=original["median_seconds"] / ours["median_seconds"]))
            print(f"{label:22} p={workers:<2}{' (SMT)' if workers > physical_cores else '      '} "
                  f"ours {ours['algorithm']} {ours['median_seconds']*1000:.3f}ms vs original "
                  f"{original['algorithm']} {original['median_seconds']*1000:.3f}ms -> "
                  f"{comparisons[-1]['ratio_original_over_ours']:.2f}x", flush=True)
    metadata["like_for_like"] = comparisons
    summaries = []
    for workers in threads:
        original = [r for r in selection if r["threads"] == workers and r["algorithm"].startswith("orionet-")]
        ours = [r for r in selection if r["threads"] == workers and not r["algorithm"].startswith("orionet-")]
        if not original or not ours:
            continue
        best_original = min(original, key=lambda r: r["median_seconds"])
        best_ours = min(ours, key=lambda r: r["median_seconds"])
        summary = dict(threads=workers, uses_smt=workers > physical_cores, original_algorithm=best_original["algorithm"],
            original_step=best_original["upstream_step"], original_delta=best_original["delta"],
            original_seconds=best_original["median_seconds"], original_partitions=best_original["upstream_partitions"],
            our_algorithm=best_ours["algorithm"], our_delta=best_ours["delta"], our_seconds=best_ours["median_seconds"],
            speedup_vs_best_original=best_original["median_seconds"] / best_ours["median_seconds"])
        summaries.append(summary)
        print(f"best_any p={workers}: best original {summary['original_algorithm']} "
              f"{summary['original_seconds']*1000:.3f}ms; best ours {summary['our_algorithm']} "
              f"{summary['our_seconds']*1000:.3f}ms; ratio={summary['speedup_vs_best_original']:.3f}x", flush=True)
    # Kept for completeness; may pair different algorithms. Use like_for_like.
    metadata["best_any"] = summaries
    metadata["complete"] = True
    args.output.write_text(json.dumps(metadata, indent=2) + "\n")
    with args.output.with_suffix(".csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["algorithm", "threads", "delta", "upstream_step", "simd", "partitions", "run", "seconds"])
        writer.writeheader()
        for record in records:
            for index, seconds in enumerate(record["seconds"]):
                writer.writerow(dict(algorithm=record["algorithm"], threads=record["threads"], delta=record["delta"],
                    upstream_step=record["upstream_step"], simd=record["simd_mode"], partitions=record["upstream_partitions"], run=index, seconds=seconds))


if __name__ == "__main__":
    main()
