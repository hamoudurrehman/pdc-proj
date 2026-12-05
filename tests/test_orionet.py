#!/usr/bin/env python3
"""Exercise ORIGINAL Orionet kernels through the common loader/CLI/verifier.

Small random cases use independent Python Floyd-Warshall expected distances.
Boundary batches force <=31-source partitions and preserve original query order.
"""
import json
import pathlib
import random
import subprocess
import sys
import tempfile

binary = str(pathlib.Path(sys.argv[1]).resolve())
checks = 0


def execute(graph, queries, algorithm, threads=1, extra=(), success=True):
    command = [binary, "--graph", str(graph), "--queries", str(queries), "--algorithm", algorithm,
               "--threads", str(threads), "--repeat", "2", "--warmup", "1", "--verify", "--json", *map(str, extra)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=60)
    if (result.returncode == 0) != success:
        raise AssertionError(f"Unexpected exit {result.returncode}: {command}\n{result.stdout}\n{result.stderr}")
    return json.loads(result.stdout) if success else None


expected = [10, 12, None, 0, 10, 10]
for step in ["delta", "rho", "bellman-ford"]:
    for algorithm in ["orionet-et", "orionet-bids", "orionet-multi"]:
        for threads in [1, 4]:
            result = execute("data/hand.graph", "data/hand.queries", algorithm, threads,
                             ["--upstream-step", step, "--delta", 3])
            assert result["distances"] == expected, result
            assert result["implementation"] == "original-orionet-with-adapter" and result["distance_bits"] == 32
            assert result["verified"] and len(result["orionet_commit"]) == 40
            assert result["upstream_range_guard"] == "static"
            checks += len(expected)
print("PASS original ET/BiDS/Multi-BiDS; delta/rho/Bellman-Ford; repeats, resets, identity and disconnected queries", flush=True)

with tempfile.TemporaryDirectory(prefix="pdc-orionet-") as temp:
    root = pathlib.Path(temp)
    graph, queries = root / "graph.txt", root / "queries.txt"
    rng = random.Random(20261205)
    for trial in range(8):
        n = 12 + trial * 3
        edges = [(u - 1, u, rng.randint(1, 100)) for u in range(1, n - 1)]
        for u in range(n - 1):
            for v in range(u + 2, n - 1):
                if rng.random() < .2:
                    edges.append((u, v, rng.randint(1, 100)))
        d = [[float("inf")] * n for _ in range(n)]
        for u in range(n):
            d[u][u] = 0
        for u, v, w in edges:
            d[u][v] = d[v][u] = w
        for k in range(n):
            for u in range(n):
                for v in range(n):
                    d[u][v] = min(d[u][v], d[u][k] + d[k][v])
        pairs = [(rng.randrange(n), rng.randrange(n)) for _ in range(100)]
        pairs += [(0, n - 1), (n - 1, n - 1), pairs[0]]
        want = [None if d[s][t] == float("inf") else d[s][t] for s, t in pairs]
        graph.write_text(f"{n} {len(edges)}\n" + "".join(f"{u} {v} {w}\n" for u, v, w in edges))
        queries.write_text("".join(f"{s} {t}\n" for s, t in pairs))
        for algorithm in ["orionet-et", "orionet-bids", "orionet-multi", "balanced", "adaptive"]:
            for threads in [1, 4]:
                result = execute(graph, queries, algorithm, threads, ["--delta", 8, "--batch-kernel", "balanced"])
                assert result["distances"] == want, (trial, algorithm, threads, result)
                checks += len(pairs)
    # More than 31 endpoint labels, >32 queries, partial partition, repeats.
    graph.write_text("80 79\n" + "".join(f"{v-1} {v} 1\n" for v in range(1, 80)))
    pairs = [(i % 80, (79 - i) % 80) for i in range(257)]
    queries.write_text("".join(f"{s} {t}\n" for s, t in pairs))
    for limit in [2, 15, 31]:
        for threads in [1, 2, 4, 8]:
            result = execute(graph, queries, "orionet-multi", threads,
                             ["--upstream-source-limit", limit, "--delta", 1])
            assert result["distances"] == [abs(s - t) for s, t in pairs]
            assert result["upstream_partitions"] > 1
            checks += len(pairs)
    queries.write_text("")
    for algorithm in ["orionet-et", "orionet-bids", "orionet-multi"]:
        assert execute(graph, queries, algorithm)["distances"] == []
    graph.write_text("3 2\n0 1 1000000000\n1 2 1000000000\n")
    queries.write_text("0 2\n")
    execute(graph, queries, "orionet-bids", success=False)
    # Paper-scale weights (2^18) on a graph beyond the static n*max_weight bound:
    # refused by default; admitted only in runtime-verified mode, which itself
    # requires every answer to be checked (--verify here, --expected in sweeps).
    leaves, weight = 5000, 1 << 18
    graph.write_text(f"{leaves + 1} {leaves}\n" + "".join(f"0 {v} {weight}\n" for v in range(1, leaves + 1)))
    queries.write_text("1 2\n3 4000\n0 5000\n7 7\n")
    execute(graph, queries, "orionet-bids", success=False)
    for algorithm in ["orionet-et", "orionet-bids", "orionet-multi"]:
        result = execute(graph, queries, algorithm, threads=2,
                         extra=["--delta", 1 << 15, "--upstream-range", "runtime-verified"])
        assert result["distances"] == [2 * weight, 2 * weight, weight, 0], result
        assert result["verified"] and result["upstream_range_guard"] == "runtime-verified", result
        checks += 4
    unverified = [binary, "--graph", str(graph), "--queries", str(queries), "--algorithm", "orionet-bids",
                  "--upstream-range", "runtime-verified", "--repeat", "1", "--warmup", "0"]
    assert subprocess.run(unverified, capture_output=True, text=True, timeout=60).returncode != 0
    graph.write_text("3 2\n0 1 400000000\n1 2 400000000\n")  # single weights beyond uint32/16
    queries.write_text("0 2\n")
    execute(graph, queries, "orionet-bids", extra=["--upstream-range", "runtime-verified"], success=False)
    execute("data/hand.graph", "data/hand.queries", "orionet-bids", extra=["--profile", root / "invalid.csv"], success=False)
    for option, value in [("--upstream-step", "invalid"), ("--upstream-source-limit", 32),
                          ("--upstream-source-limit", 1), ("--upstream-rho", 0)]:
        execute("data/hand.graph", "data/hand.queries", "orionet-bids", extra=[option, value], success=False)
    comparison = root / "comparison.json"
    subprocess.run([sys.executable, "scripts/compare_orionet.py", "--binary", binary,
        "--graph", "data/hand.graph", "--queries", "data/hand.queries", "--threads", "1,2",
        "--deltas", "3", "--algorithms", "orionet-bids,orionet-multi,balanced,adaptive",
        "--repeat", "1", "--warmup", "0", "--output", str(comparison)], check=True,
        capture_output=True, text=True, timeout=60)
    report = json.loads(comparison.read_text())
    assert report["complete"] and len(report["records"]) == 8 and len(report["best_any"]) == 2
    assert {c["comparison"] for c in report["like_for_like"]} == {"c1-balanced-vs-bids", "batch"}
    assert len({r["distance_sha256"] for r in report["records"]}) == 1
    assert comparison.with_suffix(".csv").exists()
    subprocess.run([sys.executable, "scripts/compare_orionet.py", "--binary", binary,
        "--graph", "data/hand.graph", "--queries", "data/hand.queries", "--threads", "1,2",
        "--deltas", "3,8", "--algorithms", "orionet-bids,orionet-multi,balanced,adaptive",
        "--repeat", "1", "--warmup", "0", "--resume", "--output", str(comparison)], check=True,
        capture_output=True, text=True, timeout=60)
    resumed = json.loads(comparison.read_text())
    assert resumed["complete"] and len(resumed["records"]) == 16
    assert len({r["distance_sha256"] for r in resumed["records"]}) == 1
print(f"PASS {checks} cross-implementation distances, endpoint-mask bounds and adapter error handling")
