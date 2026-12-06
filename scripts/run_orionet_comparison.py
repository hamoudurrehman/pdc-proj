#!/usr/bin/env python3
"""Fair Orionet comparison on one prepared dataset (all query sets).

    make orionet
    python3 scripts/run_orionet_comparison.py --dataset ~/pdc-data/lj --output results/orionet/lj
    python3 scripts/plot_results.py orionet results/orionet/lj

Settings follow the paper (Dong et al., SPAA 2025, Section 6) where a laptop
allows it: largest connected component, weights uniform in [1, 2^18] (from
scripts/fetch_datasets.py), source-target pairs at the 1st/50th/99th distance
percentile, and a Delta sweep scaled to the weights (2^12..2^21, which includes
Orionet's own default 2^15). Both implementations read the same CSR, answer
the same queries in the same order, run on the same pinned cores and are
timed the same way; every distance is checked. Differences we cannot remove
(the paper used 96 cores and billion-edge graphs) must be stated in the report.

Workloads (one compare_orionet.py run each, JSON + CSV per workload):
  p01, p50, p99            single queries: original BiDS against our BiDS and C1
                           (--with-et adds both early-termination variants)
  batch32, batch64         mixed batch: original BiDS and Multi-BiDS against our
                           across-queries and C3 adaptive
  unit-batch32/64          unit weights: original BiDS/Multi-BiDS against C2, MS-BFS
"""
import argparse
import os
import pathlib
import subprocess
import sys

SINGLE = "orionet-bids,bids,balanced"
BATCH = "orionet-bids,orionet-multi,inter,adaptive"
UNIT = "orionet-bids,orionet-multi,msbfs,bitbfs"
WORKLOADS = {
    "p01": ("weighted", "p01.queries", SINGLE),
    "p50": ("weighted", "p50.queries", SINGLE),
    "p99": ("weighted", "p99.queries", SINGLE),
    "batch32": ("weighted", "batch32.queries", BATCH),
    "batch64": ("weighted", "batch64.queries", BATCH),
    "unit-batch32": ("unit", "batch32.queries", UNIT),
    "unit-batch64": ("unit", "batch64.queries", UNIT),
}


def default_threads():
    logical = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count() or 1
    cores = set()
    for cpu in range(logical):
        topology = pathlib.Path(f"/sys/devices/system/cpu/cpu{cpu}/topology")
        try:
            cores.add(((topology / "physical_package_id").read_text(), (topology / "core_id").read_text()))
        except OSError:
            cores.add(cpu)
    return ",".join(map(str, sorted({1, len(cores), logical})))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dataset", type=pathlib.Path, required=True, help="Folder holding weighted/ and unit/")
    parser.add_argument("--output", type=pathlib.Path, required=True)
    parser.add_argument("--binary", type=pathlib.Path, default=pathlib.Path("build/ppsp-orionet"))
    parser.add_argument("--workloads", default="p01,p50,p99,batch64,unit-batch64")
    parser.add_argument("--with-et", action="store_true", help="Also compare early termination (slow)")
    parser.add_argument("--threads", default=default_threads(), help="Default: 1, physical cores, logical CPUs")
    parser.add_argument("--deltas", default="auto")
    parser.add_argument("--repeat", type=int, default=5)
    parser.add_argument("--timeout", type=int, default=7200, help="Seconds per single configuration")
    args = parser.parse_args()
    if not args.binary.exists():
        sys.exit(f"{args.binary} not found; run `make orionet` first")
    dataset = args.dataset.expanduser()
    scripts = pathlib.Path(__file__).resolve().parent
    args.output.mkdir(parents=True, exist_ok=True)
    for name in args.workloads.split(","):
        if name not in WORKLOADS:
            sys.exit(f"Unknown workload {name}; choose from {', '.join(WORKLOADS)}")
        kind, queries, algorithms = WORKLOADS[name]
        if args.with_et and algorithms == SINGLE:
            algorithms = "orionet-et,et," + algorithms
        folder = dataset / kind
        output = args.output / f"{name}.json"
        command = [sys.executable, str(scripts / "compare_orionet.py"), "--binary", str(args.binary),
                   "--graph", str(folder / "graph.txt"), "--queries", str(folder / queries),
                   "--threads", args.threads, "--deltas", args.deltas if kind == "weighted" else "1",
                   "--algorithms", algorithms, "--repeat", str(args.repeat), "--warmup", "1",
                   "--timeout", str(args.timeout), "--output", str(output)]
        if kind == "unit":
            command.append("--unit")
        if output.exists():
            command.append("--resume")  # continue an interrupted sweep
        print(f"== {name}: {' '.join(command)}", flush=True)
        subprocess.run(command, check=True)
    print(f"Done. Plot with: python3 scripts/plot_results.py orionet {args.output}")


if __name__ == "__main__":
    main()
