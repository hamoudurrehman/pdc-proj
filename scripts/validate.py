#!/usr/bin/env python3
"""Validate every applicable implementation on at least 1,000 identical queries.

Example: python3 scripts/validate.py --graph data/prepared/graph.txt \
    --queries data/prepared/random.queries --output results/validation.json
Use --unit for plain BFS/MS-BFS/C2 comparisons. The first command computes the
independent Dijkstra/BFS answers (proposal 5.1: sequential Dijkstra, or BFS for
C2); every later command is checked against those saved answers outside the
timed section (ppsp --expected). Any mismatch fails. --delta auto uses W/8.
"""
import argparse
import hashlib
import itertools
import json
import pathlib
import subprocess

from pdc_common import ExpectedCache, auto_deltas, max_weight


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=pathlib.Path, default=pathlib.Path("build/ppsp"))
    parser.add_argument("--graph", type=pathlib.Path, required=True)
    parser.add_argument("--queries", type=pathlib.Path, required=True)
    parser.add_argument("--format", choices=["edge", "dimacs", "snap"], default="edge")
    parser.add_argument("--threads", default="1,2,4,8")
    parser.add_argument("--minimum-queries", type=int, default=1000)
    parser.add_argument("--unit", action="store_true")
    parser.add_argument("--include-orionet", action="store_true", help="Also check the original kernels; requires build/ppsp-orionet")
    parser.add_argument("--delta", default="auto", help="Stepping width, or auto (W/8 for weights up to W)")
    parser.add_argument("--output", type=pathlib.Path, required=True)
    parser.add_argument("--timeout", type=int, default=7200)
    args = parser.parse_args()
    args.delta = auto_deltas(max_weight(args.graph, args.unit))[-1] if args.delta == "auto" else int(args.delta)
    query_count = sum(bool(line.strip()) and not line.lstrip().startswith(("#", "%"))
                      for line in args.queries.read_text().splitlines())
    if query_count < args.minimum_queries or args.minimum_queries < 1:
        parser.error(f"Need at least {args.minimum_queries} queries; found {query_count}")
    threads = [int(t) for t in args.threads.split(",")]
    weighted = ["dijkstra", "bidijkstra", "et", "bids", "balanced", "serial", "inter", "intra", "adaptive"]
    algorithms = ["dijkstra", "bfs", "msbfs", "bitbfs"] if args.unit else weighted
    if args.include_orionet:
        algorithms += ["orionet-et", "orionet-bids", "orionet-multi"]
    expected = None
    records = []
    oracle = ExpectedCache()
    for algorithm in algorithms:
        cases = itertools.product(
            [1] if algorithm in ["dijkstra", "bidijkstra", "bfs", "serial"] else threads,
            ["bids", "balanced"] if algorithm in ["inter", "intra", "adaptive"] else ["bids"],
            ["scalar", "auto"] if algorithm in ["msbfs", "bitbfs"] else ["scalar"],
        )
        for workers, kernel, simd in cases:
            command = [str(args.binary.resolve()), "--graph", str(args.graph), "--format", args.format,
                       "--queries", str(args.queries), "--algorithm", algorithm, "--threads", str(workers),
                       "--batch-kernel", kernel, "--simd", simd, "--delta", str(args.delta), "--work-cap", "64",
                       "--warmup", "0", "--repeat", "1", *oracle.flags(), "--json"]
            if args.unit:
                command.append("--unit")
            process = subprocess.run(command, text=True, capture_output=True, timeout=args.timeout)
            if process.returncode:
                raise RuntimeError(f"Validation failed: {command}\n{process.stderr}")
            result = json.loads(process.stdout)
            if expected is None:
                expected = result["distances"]
                oracle.record(expected)
            if result["distances"] != expected or not result["verified"]:
                raise RuntimeError(f"Cross-algorithm mismatch: {algorithm}, threads={workers}, kernel={kernel}")
            result["distance_sha256"] = hashlib.sha256(json.dumps(result.pop("distances")).encode()).hexdigest()
            result["command"] = command
            records.append(result)
            print(f"PASS {algorithm:11} kernel={kernel:8} threads={workers} simd={simd}: {query_count} queries", flush=True)
    oracle.close()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(dict(passed=True, query_count=query_count, delta=args.delta,
        distance_comparisons=query_count * len(records), unit=args.unit,
        includes_original_orionet=args.include_orionet, records=records), indent=2) + "\n")


if __name__ == "__main__":
    main()
