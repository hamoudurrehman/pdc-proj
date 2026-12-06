#!/usr/bin/env python3
"""Run the proposal's E1-E5 workflow using ONE prepared dataset and executable.

python3 scripts/run_experiments.py --prepared data/weighted --unit-prepared data/unit \
    --output results/machine-name
Prepare the weighted and unit datasets separately with `ppsp prepare`; distance
percentiles are recomputed after changing weights. Run this command separately
on each laptop. --smoke reduces sweep sizes/repetitions and labels its manifest;
it checks the pipeline, not the full experimental plan. --plan prints commands.
--experiments E1,E3 runs a subset. --deltas auto scales Delta to the weights.
machine.txt records the CPU, memory, OS and compiler next to the results.
"""
import argparse
import json
import pathlib
import platform
import shlex
import subprocess
import sys

from pdc_common import auto_deltas, max_weight

EXPERIMENTS = ["E1", "E2", "E3", "E4", "E5"]


def machine_report():
    """CPU/memory/OS/compiler facts for the report's experimental-setup table."""
    sections = [("uname -a", ["uname", "-a"]), ("lscpu", ["lscpu"]), ("free -h", ["free", "-h"]),
                ("g++ --version", ["g++", "--version"]), ("/etc/os-release", ["cat", "/etc/os-release"]),
                ("nproc", ["nproc"]),
                ("power (AC online: 1 = charger, 0 = battery)",
                 ["sh", "-c", "cat /sys/class/power_supply/A*/online 2>/dev/null || echo unknown"]),
                ("cpufreq governor", ["sh", "-c", "cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor 2>/dev/null || echo unknown"])]
    text = [f"python {platform.python_version()}"]
    for title, command in sections:
        try:
            output = subprocess.run(command, text=True, capture_output=True, timeout=30).stdout
        except (OSError, subprocess.SubprocessError) as error:
            output = f"unavailable: {error}"
        text.append(f"== {title}\n{output.strip()}")
    return "\n\n".join(text) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=pathlib.Path, default=pathlib.Path("build/ppsp"))
    parser.add_argument("--prepared", type=pathlib.Path, required=True)
    parser.add_argument("--unit-prepared", type=pathlib.Path, required=True)
    parser.add_argument("--output", type=pathlib.Path, required=True)
    parser.add_argument("--threads", default="1,2,4,8")
    parser.add_argument("--deltas", default="auto", help="Comma-separated list, or auto (scaled to max weight)")
    parser.add_argument("--thresholds", default="512,2048,8192")
    parser.add_argument("--caps", default="20000,1000000", help="C3 work caps (edges) before deferral")
    parser.add_argument("--e4-batch", type=int, choices=[32, 64, 256], default=64)
    parser.add_argument("--e4-kernels", default="bids", help="C3 inner kernels: bids and/or balanced")
    parser.add_argument("--e4-fixed-kernels", default="bids,balanced", help="Kernels for the fixed batch policies")
    parser.add_argument("--e4-fixed-policies", default="serial,inter,intra",
                        help="Fixed policies; serial repeats the sequential baseline and can be left out")
    parser.add_argument("--e4-delta", type=int, help="Single Delta for E4 (default: W/8, Orionet's scale)")
    parser.add_argument("--e4-threads", help="Thread counts for E4 (default: --threads)")
    parser.add_argument("--experiments", default=",".join(EXPERIMENTS))
    parser.add_argument("--timeout", type=int, default=7200, help="Seconds per single ppsp configuration")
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
    selected = set(args.experiments.upper().split(","))
    if not selected or selected - set(EXPERIMENTS):
        parser.error(f"--experiments must be a subset of {','.join(EXPERIMENTS)}")
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "machine.txt").write_text(machine_report())
    commands = []
    threads = "1,2" if args.smoke else args.threads
    delta_list = auto_deltas(max_weight(args.prepared / "graph.txt")) if args.deltas == "auto" else \
        [int(x) for x in args.deltas.split(",")]
    deltas = str(delta_list[0]) if args.smoke else ",".join(map(str, delta_list))
    # Profiling uses one representative Delta (W/8 under auto, Orionet's default scale).
    profile_delta = delta_list[min(1, len(delta_list) - 1)]
    repetitions = "1" if args.smoke else "5"

    def benchmark(name, folder, query_file, algorithms, extra=(), delta_list=None, thread_list=None):
        commands.append([sys.executable, str(scripts / "benchmark.py"), "--binary", str(args.binary.resolve()),
            "--graph", str(folder / "graph.txt"), "--queries", str(folder / query_file),
            "--threads", thread_list or threads, "--deltas", delta_list or deltas, "--repeat", repetitions, "--warmup", "1",
            "--timeout", str(args.timeout), "--algorithms", algorithms, "--output", str(args.output / (name + ".csv")), *extra])

    # E1: ET/BiDS thread scaling. E2: C1 against BiDS. Same runs when both are chosen.
    e12 = [a for a, e in [("et", "E1"), ("bids", "E1"), ("bids", "E2"), ("balanced", "E2")] if e in selected]
    if e12:
        for label in ["p01", "p50", "p99"]:
            benchmark("E1-E2-" + label, args.prepared, label + ".queries", ",".join(dict.fromkeys(e12)))
    if "E3" in selected:
        for size in [32, 64, 256]:
            benchmark(f"E3-batch{size}", args.unit_prepared, f"batch{size}.queries", "bfs,msbfs,bitbfs",
                      ["--baseline", "bfs", "--simd", "scalar,auto"])
    if "E4" in selected:
        # E4 compares batch policies, so it uses one Delta; E1/E2 cover the Delta sweep.
        batch, e4_delta = f"batch{args.e4_batch}.queries", str(args.e4_delta or profile_delta)
        e4_threads = None if args.smoke else args.e4_threads
        benchmark("E4-fixed", args.prepared, batch, args.e4_fixed_policies,
                  ["--batch-kernels", args.e4_fixed_kernels], e4_delta, e4_threads)
        benchmark("E4-adaptive", args.prepared, batch, "adaptive",
                  ["--batch-kernels", args.e4_kernels, "--schedules", "static,dynamic,guided",
                   "--thresholds", "2048" if args.smoke else args.thresholds,
                   "--caps", "64" if args.smoke else args.caps], e4_delta, e4_threads)
    # Profiling runs are distinct from timings because per-atomic timers perturb
    # execution. Atomic worker durations may exceed elapsed wall time.
    profile_threads = max(int(t) for t in threads.split(","))
    for algorithm in ["bids", "balanced", "adaptive", "bitbfs"] if "E5" in selected else []:
        folder = args.unit_prepared if algorithm == "bitbfs" else args.prepared
        commands.append([str(args.binary.resolve()), "--graph", str(folder / "graph.txt"),
            "--queries", str(folder / "batch32.queries"), "--algorithm", algorithm,
            "--batch-kernel", "balanced", "--threads", str(profile_threads),
            "--delta", "1" if algorithm == "bitbfs" else str(profile_delta),
            "--work-cap", "64", "--repeat", "1", "--warmup", "0", "--verify", "--json",
            "--profile", str(args.output / ("E5-" + algorithm + ".csv"))])
    execution = dict(smoke=args.smoke, experiments=sorted(selected), deltas=delta_list,
                     commands=commands, completed=0, complete=False)
    log = args.output / "execution.json"
    log.write_text(json.dumps(execution, indent=2) + "\n")
    for index, command in enumerate(commands):
        if args.plan:
            print(shlex.join(command))
            continue
        command_log = args.output / f"command-{index + 1:02d}.log"
        print(f"Running experiment {index + 1}/{len(commands)} (progress: {command_log})", flush=True)
        # No overall time limit: a full sweep on a large graph takes hours. Each
        # single ppsp configuration is still limited by --timeout in benchmark.py.
        with command_log.open("w") as stream:
            process = subprocess.run(command, text=True, stdout=stream, stderr=subprocess.STDOUT)
        if process.returncode:
            # Keep going: one failed experiment must not cost the others.
            tail = "".join(command_log.read_text().splitlines(True)[-5:])
            print(f"FAILED experiment {index + 1}: {shlex.join(command)}\n{tail}", flush=True)
            execution.setdefault("failed", []).append(dict(index=index + 1, log=command_log.name))
        else:
            execution["completed"] += 1
        log.write_text(json.dumps(execution, indent=2) + "\n")
    execution["complete"] = not args.plan and not execution.get("failed")
    log.write_text(json.dumps(execution, indent=2) + "\n")
    if execution.get("failed"):
        sys.exit(f"{len(execution['failed'])} experiment(s) failed; see execution.json")
    print("Plan written" if args.plan else "PASS E1-E5 workflow" + (" (smoke configuration)" if args.smoke else ""))


if __name__ == "__main__":
    main()
