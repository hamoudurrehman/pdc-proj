#!/usr/bin/env python3
"""Seeded undirected test/benchmark graphs and matching zero-based queries.

Example: python3 scripts/generate_graph.py --kind rmat --vertices 32768 --edges 131072 \
    --queries 128 --output /tmp/pdc.graph --query-output /tmp/pdc.queries
RMAT uses quadrant probabilities .57/.19/.19/.05; optional chain augmentation
is explicitly recorded because it changes the generated distribution.
"""
import argparse
import math
import pathlib
import random


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kind", choices=["random", "rmat", "grid", "path", "hub"], default="random")
    parser.add_argument("--vertices", type=int, default=10000)
    parser.add_argument("--edges", type=int)
    parser.add_argument("--queries", type=int, default=128)
    parser.add_argument("--max-weight", type=int, default=100)
    parser.add_argument("--seed", type=int, default=20261205)
    parser.add_argument("--connected", action="store_true", help="Add a chain before random/RMAT sampling")
    parser.add_argument("--output", type=pathlib.Path, required=True)
    parser.add_argument("--query-output", type=pathlib.Path, required=True)
    args = parser.parse_args()
    n = args.vertices
    if n < 1 or args.queries < 0 or args.max_weight < 1:
        parser.error("vertices/max-weight must be positive; queries must be nonnegative")
    if args.edges is not None and args.kind not in ["random", "rmat"]:
        parser.error("--edges applies only to random and RMAT graphs")
    m = args.edges if args.edges is not None else min(4 * n, n * (n - 1) // 2)
    if not 0 <= m <= n * (n - 1) // 2:
        parser.error("Requested edge count is impossible for a simple graph")
    if args.connected and m < n - 1 and args.kind in ["random", "rmat"]:
        parser.error("Connected graphs need at least n-1 edges")
    rng = random.Random(args.seed)
    edges = {}

    def add(u, v):
        if u == v:
            return
        key = (min(u, v), max(u, v))
        if key not in edges:
            edges[key] = rng.randint(1, args.max_weight)

    if args.kind == "grid":
        width = max(1, math.isqrt(n))
        for u in range(n):
            if u % width + 1 < width and u + 1 < n:
                add(u, u + 1)
            if u + width < n:
                add(u, u + width)
    elif args.kind == "path":
        for u in range(1, n):
            add(u - 1, u)
    elif args.kind == "hub":
        for u in range(1, n):
            add(0, u)
    else:
        if args.connected:
            for u in range(1, n):
                add(u - 1, u)
        scale = (n - 1).bit_length()
        attempts = 0
        while len(edges) < m:
            attempts += 1
            if attempts > max(100000, 200 * m):
                parser.error("Too many duplicate samples; reduce density or choose --kind random")
            if args.kind == "random":
                u, v = rng.randrange(n), rng.randrange(n)
            else:
                u = v = 0
                for bit in range(scale):
                    quadrant = rng.random()
                    if quadrant >= .76:
                        u |= 1 << bit
                    if .57 <= quadrant < .76 or quadrant >= .95:
                        v |= 1 << bit
                if u >= n or v >= n:
                    continue
            add(u, v)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    partial = args.output.with_name(args.output.name + ".part")  # never leave a truncated graph
    with partial.open("w") as out:
        out.write(f"# generated kind={args.kind} seed={args.seed} connected_augmentation={args.connected}\n")
        out.write(f"{n} {len(edges)}\n")
        for (u, v), weight in sorted(edges.items()):
            out.write(f"{u} {v} {weight}\n")
    partial.replace(args.output)
    # Separate RNG means query selection is stable across graph representations.
    query_rng = random.Random(args.seed ^ 0x51455259)
    args.query_output.parent.mkdir(parents=True, exist_ok=True)
    with args.query_output.open("w") as out:
        out.write(f"# uniform query pairs seed={args.seed}; not distance-percentile sampling\n")
        for _ in range(args.queries):
            out.write(f"{query_rng.randrange(n)} {query_rng.randrange(n)}\n")
    print(f"Wrote {n} vertices, {len(edges)} undirected edges, {args.queries} queries")


if __name__ == "__main__":
    main()
