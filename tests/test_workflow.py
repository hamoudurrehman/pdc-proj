#!/usr/bin/env python3
"""Independent checks of dataset preparation, profiling and experiment wiring."""
import csv
import json
import pathlib
import subprocess
import sys
import tempfile

binary = str(pathlib.Path(sys.argv[1]).resolve())


def run(*args, success=True):
    result = subprocess.run([binary, *map(str, args)], text=True, capture_output=True, timeout=60)
    assert (result.returncode == 0) == success, (args, result.stdout, result.stderr)
    return result


def distances(graph):
    lines = [line.split() for line in graph.read_text().splitlines() if line and not line.startswith("#")]
    n, _ = map(int, lines[0])
    d = [[float("inf")] * n for _ in range(n)]
    for i in range(n):
        d[i][i] = 0
    for u, v, w in (map(int, row) for row in lines[1:]):
        d[u][v] = d[v][u] = min(d[u][v], w)
    for k in range(n):
        for i in range(n):
            for j in range(n):
                d[i][j] = min(d[i][j], d[i][k] + d[k][j])
    return d


matrix = distances(pathlib.Path("data/hand.graph"))
with pathlib.Path("data/hand.expected.csv").open() as file:
    for row in csv.DictReader(file):
        source = int(row["source"])
        for target in range(8):
            value = row[str(target)]
            assert matrix[source][target] == (float("inf") if value == "INF" else int(value))

with tempfile.TemporaryDirectory(prefix="pdc-workflow-") as temp:
    root = pathlib.Path(temp)
    prepared, unit = root / "weighted", root / "unit"
    for folder, extra in [(prepared, []), (unit, ["--unit"])]:
        run("prepare", "--graph", "data/hand.graph", "--output", folder,
            "--pairs", 20, "--random-queries", 1000, "--seed", 9, *extra)
        metadata = json.loads((folder / "manifest.json").read_text())
        assert metadata["vertices"] == 7 and metadata["validation_queries"] == 1000
        assert len((folder / "random.queries").read_text().splitlines()) == 1000
        for size in [32, 64, 256]:
            assert len((folder / f"batch{size}.queries").read_text().splitlines()) == size
        mapping = list(csv.DictReader((folder / "vertex-map.csv").open()))
        assert mapping[-1] == {"original_id": "7", "component_id": "-1"}
        oracle = distances(folder / "graph.txt")
        labels = list(csv.DictReader((folder / "percentiles.csv").open()))
        assert len(labels) == 60
        for row in labels:
            p, source, target = int(row["percentile"]), int(row["source"]), int(row["target"])
            ordered = sorted((distance, v) for v, distance in enumerate(oracle[source]) if v != source)
            rank = (p * len(ordered) + 99) // 100
            assert (int(row["distance"]), target) == ordered[rank - 1]
            assert int(row["rank"]) == rank
    snap = root / "snap.txt"
    snap.write_text("# directed pairs, duplicates and a smaller component\n0 1\n1 0\n1 2\n2 1\n4 5\n")
    for name in ["snap1", "snap2"]:
        run("prepare", "--graph", snap, "--format", "snap", "--random-weights", 262144,
            "--seed", 11, "--pairs", 2, "--output", root / name)
    assert (root / "snap1/graph.txt").read_bytes() == (root / "snap2/graph.txt").read_bytes()
    assert json.loads((root / "snap1/manifest.json").read_text())["vertices"] == 3
    run("prepare", "--graph", snap, "--format", "snap", "--output", root / "bad",
        "--unit", "--random-weights", 10, success=False)
    for algorithm in ["et", "bids", "balanced", "adaptive", "msbfs", "bitbfs"]:
        folder = unit if algorithm in ["msbfs", "bitbfs"] else prepared
        profile = root / (algorithm + ".csv")
        command = ["--graph", folder / "graph.txt", "--queries", folder / "batch64.queries",
                   "--algorithm", algorithm, "--threads", 4, "--threshold", 0, "--edge-grain", 1,
                   "--work-cap", 1, "--batch-kernel", "balanced", "--delta", 3,
                   "--repeat", 2, "--warmup", 1, "--verify", "--json"]
        plain = json.loads(run(*command).stdout)
        traced = json.loads(run(*command, "--profile", profile).stdout)
        assert plain["distances"] == traced["distances"] and traced["profiled"]
        rows = list(csv.DictReader(profile.open()))
        assert rows and {int(r["run"]) for r in rows} == {0, 1}
        for row in rows:
            assert 0 <= int(row["query_index"]) < 64
            assert int(row["query_index"]) + int(row["query_count"]) <= 64
            for key in ["relaxation_seconds", "merge_seconds", "atomic_worker_seconds"]:
                assert float(row[key]) >= 0
        if algorithm == "adaptive":
            assert {int(r["attempt"]) for r in rows} == {0, 1}
    result = json.loads(run("--graph", unit / "graph.txt", "--queries", unit / "batch256.queries",
                            "--algorithm", "bfs", "--verify", "--json", "--repeat", 1).stdout)
    assert result["verification_oracle"] == "bfs" and result["verified"]
    output = root / "plan"
    subprocess.run([sys.executable, "scripts/run_experiments.py", "--binary", binary,
                    "--prepared", str(prepared), "--unit-prepared", str(unit),
                    "--output", str(output), "--plan"], check=True, capture_output=True, timeout=30)
    execution = json.loads((output / "execution.json").read_text())
    assert len(execution["commands"]) == 12 and not execution["complete"]
    benchmark = root / "unit-benchmark.csv"
    subprocess.run([sys.executable, "scripts/benchmark.py", "--binary", binary,
                    "--graph", str(unit / "graph.txt"), "--queries", str(unit / "batch32.queries"),
                    "--algorithms", "bfs,bitbfs", "--threads", "1,2", "--repeat", "1", "--warmup", "0",
                    "--output", str(benchmark)], check=True, capture_output=True, timeout=60)
    metadata = json.loads(benchmark.with_suffix(".json").read_text())
    assert metadata["baseline_algorithm"] == "bfs" and len(metadata["binary_sha256"]) == 64
    assert all(r["baseline_algorithm"] == "bfs" and "thread_efficiency" in r for r in metadata["records"])
print("PASS exact percentiles, component/ID mapping, SNAP weights, profiling invariance and E1-E5 wiring")
