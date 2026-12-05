# Pilot only: not a fair comparison

This folder is an early pilot run (5 December 2026, i7-8650U). **Do not cite its
"speedup_vs_best_original" numbers (up to 28x) as a result.**

- The graphs are tiny and synthetic (8,192 and 4,096 vertices). The paper's
  smallest graph has 2 million. At this size Orionet's fixed per-round parallel
  overhead dominates its running time.
- The weights are at most 100 instead of the paper's [1, 2^18], and the query
  pairs are uniform random instead of being sampled at distance percentiles.
- The summary pairs the fastest of OUR methods with the fastest ORIGINAL method.
  That is often our C3 batch mode against Orionet answering one query at a
  time, which is not the same algorithm.

Comparing the same algorithm on both sides, from these same runs (median
times, RMAT, weighted): our BiDS against Orionet's BiDS is 1.37x faster at
1 thread, 1.14x at 4 threads and 0.72x (Orionet faster) at 8 hyper-threads.
On the unit-weight graph, C2 was slower than our one-way MS-BFS (0.87x and 0.73x).

For the fair comparison, use `scripts/run_orionet_comparison.py` on the
prepared paper datasets (`scripts/fetch_datasets.py`). It writes results to
`results/orionet/` and reports like-for-like pairs only.
