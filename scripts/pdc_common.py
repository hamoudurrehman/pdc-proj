"""Helpers shared by the benchmark scripts (standard library only)."""
import json
import os
import pathlib
import tempfile


def max_weight(graph, unit=False):
    """Largest edge weight in an edge-format graph (1 for --unit runs).

    A prepared folder's manifest.json records random_weight_max; otherwise
    the graph file is scanned once (about a minute for soc-LiveJournal1).
    """
    if unit:
        return 1
    graph = pathlib.Path(graph)
    manifest = graph.parent / "manifest.json"
    if manifest.exists():
        data = json.loads(manifest.read_text())
        if data.get("unit_weight"):
            return 1
        if data.get("random_weight_max", 0) > 0:
            return int(data["random_weight_max"])
    largest, header = 1, True
    with graph.open() as stream:
        for line in stream:
            if not line.strip() or line.startswith("#"):
                continue
            if header:  # "n m"
                header = False
                continue
            parts = line.split()
            if len(parts) >= 3:
                largest = max(largest, int(parts[2]))
    return largest


def auto_deltas(weight):
    """Delta sweep scaled to the weight range, as powers of two.

    W/64 and W/8. For the paper's weights W = 2^18 this gives 2^12 and 2^15
    (Orionet's own default). Unit weights use 1. Larger values (W, 8W) were
    dropped after measurement: on RMAT-18 they behaved like Bellman-Ford and
    were never faster (ET: 13.2 s at W/64, 16.7 s at W/8, 17.2 s at W and 8W).
    """
    if weight <= 1:
        return [1]
    def power_of_two(x):
        return 1 << max(0, round(x).bit_length() - 1)
    return sorted({power_of_two(max(1, weight / 64)), power_of_two(max(1, weight / 8))})


def parse_deltas(text, graph, unit=False):
    if text == "auto":
        return auto_deltas(max_weight(graph, unit))
    return [int(x) for x in text.split(",")]


class ExpectedCache:
    """Verify the first run against Dijkstra/BFS, then check every later run
    against those saved distances (ppsp --expected) instead of recomputing the
    oracle for each configuration. Every run of every case is still checked."""

    def __init__(self):
        self.path = None

    def flags(self):
        return ["--expected", self.path] if self.path else ["--verify"]

    def record(self, distances):
        if self.path:
            return
        handle, self.path = tempfile.mkstemp(prefix="ppsp-expected-", suffix=".txt")
        with os.fdopen(handle, "w") as stream:
            stream.write("".join("INF\n" if d is None else f"{d}\n" for d in distances))

    def close(self):
        if self.path:
            pathlib.Path(self.path).unlink(missing_ok=True)
            self.path = None
