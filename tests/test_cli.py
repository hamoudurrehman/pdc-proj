#!/usr/bin/env python3
"""End-to-end tests: real parser -> CSR -> selected kernel -> verified output."""
import json
import pathlib
import subprocess
import sys
import tempfile

binary = str(pathlib.Path(sys.argv[1]).resolve())


def run(*args, success=True):
    process = subprocess.run([binary, *map(str, args)], text=True, capture_output=True, timeout=30)
    if (process.returncode == 0) != success:
        raise AssertionError(f"exit={process.returncode}: {args}\n{process.stdout}\n{process.stderr}")
    return process


common = ["--graph", "data/hand.graph", "--queries", "data/hand.queries", "--threads", "4",
          "--repeat", "2", "--warmup", "1", "--verify", "--json"]
for algorithm in ["dijkstra", "bidijkstra", "et", "bids", "balanced", "serial", "inter", "intra", "adaptive"]:
    output = json.loads(run(*common, "--algorithm", algorithm, "--work-cap", "1").stdout)
    assert output["distances"] == [10, 12, None, 0, 10, 10], output
    assert output["verified"] and len(output["seconds"]) == 2
for algorithm in ["msbfs", "bitbfs"]:
    output = json.loads(run(*common, "--algorithm", algorithm, "--unit").stdout)
    assert output["distances"] == [2, 1, None, 0, 2, 2], output
    run(*common, "--algorithm", algorithm, success=False)
for algorithm in ["inter", "intra", "adaptive"]:
    output = json.loads(run(*common, "--algorithm", algorithm, "--batch-kernel", "balanced", "--work-cap", "1").stdout)
    assert output["distances"] == [10, 12, None, 0, 10, 10] and output["batch_kernel"] == "balanced"

with tempfile.TemporaryDirectory(prefix="pdc-tests-") as tmp:
    graph = pathlib.Path(tmp) / "graph.txt"
    query = pathlib.Path(tmp) / "queries.txt"
    graph.write_text("c input is symmetrized\np sp 4 3\na 1 2 3\na 2 3 4\na 3 4 5\n")
    out = json.loads(run("--graph", graph, "--format", "dimacs", "--source", 3, "--target", 0,
                         "--repeat", 1, "--warmup", 0, "--threads", 2, "--verify", "--json").stdout)
    assert out["distances"] == [12]
    graph.write_text("3 1\n0 1 2\n")
    query.write_text("")
    out = json.loads(run("--graph", graph, "--queries", query, "--json").stdout)
    assert out["queries"] == 0 and out["distances"] == []
    for bad in ["", "0 0\n", "3 2\n0 1 1\n", "3 1\n0 3 1\n", "3 1\n0 1 -1\n",
                "3 1\n0 1 0\n", "3 1\n0 1 1 extra\n", "3 0\n0 1 1\n",
                "3 1\n0 1 4611686018427387903\n"]:
        graph.write_text(bad)
        run("--graph", graph, "--source", 0, "--target", 1, success=False)
    graph.write_text("3 1\n0 1 2\n")
    for bad in ["-1 2\n", "0 3\n", "0\n", "0 1 extra\n"]:
        query.write_text(bad)
        run("--graph", graph, "--queries", query, success=False)
    subprocess.run([sys.executable, "scripts/generate_graph.py", "--vertices", "20", "--edges", "40",
                    "--queries", "33", "--connected", "--output", str(graph), "--query-output", str(query)],
                   check=True, capture_output=True, timeout=30)
    measurements = pathlib.Path(tmp) / "measurements.csv"
    subprocess.run([sys.executable, "scripts/benchmark.py", "--binary", binary, "--graph", str(graph),
                    "--queries", str(query), "--algorithms", "inter", "--threads", "1,2",
                    "--repeat", "1", "--warmup", "0", "--output", str(measurements)],
                   check=True, capture_output=True, timeout=30)
    metadata = json.loads(measurements.with_suffix(".json").read_text())
    assert len(metadata["records"]) == 3 and measurements.exists()

for option, value in [("--threads", "0"), ("--delta", "0"), ("--edge-grain", "0"),
                      ("--repeat", "0"), ("--algorithm", "missing"), ("--threads", "4294967297"),
                      ("--schedule", "invalid"), ("--simd", "invalid")]:
    run(*common, option, value, success=False)
run("--graph", "data/hand.graph", "--source", 0, success=False)

# --expected: saved oracle distances replace the per-run Dijkstra check.
with tempfile.TemporaryDirectory(prefix="pdc-expected-") as temp:
    no_verify = [a for a in common if a != "--verify"]
    saved = pathlib.Path(temp) / "expected.txt"
    saved.write_text("10\n12\nINF\n0\n10\n10\n")
    output = json.loads(run(*no_verify, "--algorithm", "balanced", "--expected", saved).stdout)
    assert output["verified"] and output["verification_oracle"] == "expected-file", output
    saved.write_text("10\n12\nINF\n0\n11\n10\n")  # one wrong value must be caught
    run(*no_verify, "--algorithm", "bids", "--expected", saved, success=False)
    saved.write_text("10\n12\n")  # wrong count
    run(*no_verify, "--algorithm", "bids", "--expected", saved, success=False)
    run(*no_verify, "--algorithm", "bids", "--expected", pathlib.Path(temp) / "missing.txt", success=False)
run("--graph", "does-not-exist", "--source", 0, "--target", 1, success=False)
assert "Delta*-stepping" in run("--help").stdout
print("PASS integrated CLI, all algorithms, verification, DIMACS and malformed inputs")
