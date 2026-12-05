#!/usr/bin/env python3
"""Run the proposal's E1-E5 workflow using ONE prepared dataset and executable.

python3 scripts/run_experiments.py --prepared data/weighted --unit-prepared data/unit \
    --output results/machine-name
Prepare the weighted and unit datasets separately with `ppsp prepare`; distance
percentiles are recomputed after changing weights. Run this command separately
on each laptop. --smoke reduces sweep sizes/repetitions and labels its manifest;
it checks the pipeline, not the full experimental plan. --plan prints commands.
"""
import argparse
import json
import pathlib
import shlex
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=pathlib.Path, default=pathlib.Path("build/ppsp"))
    parser.add_argument("--prepared", type=pathlib.Path, required=True)
    parser.add_argument("--unit-prepared", type=pathlib.Path, required=True)
    parser.add_argument("--output", type=pathlib.Path, required=True)
    parser.add_argument("--threads", default="1,2,4,8")
    parser.add_argument("--deltas", default="8,64")
    parser.add_argument("--thresholds", default="0,512,2048,8192")
    parser.add_argument("--caps", default="1000,20000")
    parser.add_argument("--timeout", type=int, default=3600)
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--plan", action="store_true")
    args = parser.parse_args()
    scripts = pathlib.Path(__file__).resolve().parent
    manifest = json.loads((args.prepared / "manifest.json").read_text())
    unit_manifest = json.loads((args.unit_prepared / "manifest.json").read_text())
    if not unit_manifest["unit_weight"]:
        parser.error("--unit-prepared must contain a unit-weight graph")
    if not args.smoke and min(manifest["pairs_per_percentile"], unit_manifest["pairs_per_percentile"]) < 20:
        parser.error("Full E1-E5 requires at least 20 queries per percentile")
    args.output.mkdir(parents=True, exist_ok=True)
    commands = []
    threads = "1,2" if args.smoke else args.threads
    deltas = "8" if args.smoke else args.deltas
    repetitions = "1" if args.smoke else "5"

    def benchmark(name, folder, query_file, algorithms, extra=()):
        commands.append([sys.executable, str(scripts / "benchmark.py"), "--binary", str(args.binary.resolve()),
            "--graph", str(folder / "graph.txt"), "--queries", str(folder / query_file),
            "--threads", threads, "--deltas", deltas, "--repeat", repetitions, "--warmup", "1",
            "--timeout", str(args.timeout), "--algorithms", algorithms, "--output", str(args.output / (name + ".csv")), *extra])

    for label in ["p01", "p50", "p99"]:
        benchmark("E1-E2-" + label, args.prepared, label + ".queries", "et,bids,balanced")
    for size in [32, 64, 256]:
        benchmark(f"E3-batch{size}", args.unit_prepared, f"batch{size}.queries", "bfs,msbfs,bitbfs",
                  ["--baseline", "bfs", "--simd", "scalar,auto"])
    benchmark("E4-fixed", args.prepared, "batch256.queries", "serial,inter,intra",
              ["--batch-kernels", "bids,balanced"])
    benchmark("E4-adaptive", args.prepared, "batch256.queries", "adaptive",
              ["--batch-kernels", "bids,balanced", "--schedules", "static,dynamic,guided",
               "--thresholds", "2048" if args.smoke else args.thresholds,
               "--caps", "64" if args.smoke else args.caps])
    # Profiling runs are distinct from timings because per-atomic timers perturb
    # execution. Atomic worker durations may exceed elapsed wall time.
    profile_threads = max(int(t) for t in threads.split(","))
    for algorithm in ["bids", "balanced", "adaptive", "bitbfs"]:
        folder = args.unit_prepared if algorithm == "bitbfs" else args.prepared
        commands.append([str(args.binary.resolve()), "--graph", str(folder / "graph.txt"),
            "--queries", str(folder / "batch32.queries"), "--algorithm", algorithm,
            "--batch-kernel", "balanced", "--threads", str(profile_threads), "--delta", "8",
            "--work-cap", "64", "--repeat", "1", "--warmup", "0", "--verify", "--json",
            "--profile", str(args.output / ("E5-" + algorithm + ".csv"))])
    execution = dict(smoke=args.smoke, commands=commands, completed=0, complete=False)
    log = args.output / "execution.json"
    log.write_text(json.dumps(execution, indent=2) + "\n")
    for index, command in enumerate(commands):
        if args.plan:
            print(shlex.join(command))
            continue
        print(f"Running experiment {index + 1}/{len(commands)}", flush=True)
        process = subprocess.run(command, text=True, capture_output=True, timeout=args.timeout)
        (args.output / f"command-{index + 1:02d}.log").write_text(process.stdout + process.stderr)
        if process.returncode:
            raise RuntimeError(f"Experiment failed: {shlex.join(command)}\n{process.stderr}")
        execution["completed"] += 1
        log.write_text(json.dumps(execution, indent=2) + "\n")
    execution["complete"] = not args.plan
    log.write_text(json.dumps(execution, indent=2) + "\n")
    print("Plan written" if args.plan else "PASS E1-E5 workflow" + (" (smoke configuration)" if args.smoke else ""))


if __name__ == "__main__":
    main()
