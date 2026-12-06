# Report Sections — Hamoud Ur Rehman (M3: i5-13450HX, WSL 2)

> Drafted from `src/parallel.cpp`, `src/batch.cpp`, `src/ppsp.hpp`, `results/m3/rmat18/`, and `results/m1/*` on branch `hamoud/m3`.  
> **For Abbas (Slides 3, 4, 6):** Key figures are in `results/m3/rmat18/plots/` (`E1-E2-p01.png`, `E1-E2-p50.png`, `E1-E2-p99.png`, `E2-work.png`, `E5-bottlenecks.png`) and `results/m1/*/plots/`. Summary numbers are in §6 and §7 below.

---

## §4. Baseline and Parallel Design (Paper Baseline, C1, and C3)

### 4.1 Graph Representation and Shared Data Structures (`src/ppsp.hpp`, `src/parallel.cpp`)

The graph `Graph` is stored in Compressed Sparse Row (CSR) format using contiguous arrays: `offset` (size `n + 1`), `neighbor` (size `m`), and `weight` (size `m`), with 32-bit vertex IDs (`Vertex = uint32_t`) and 64-bit distances (`Distance = uint64_t`, `INF = UINT64_MAX / 4`, overflow-guarded via `add_distance`).

For bidirectional search, forward (`side = 0`, from `source`) and backward (`side = 1`, from `target`) states are interleaved into `2n`-element arrays indexed by `id = 2 * v + side`, so the opposite side of any vertex-side entry is `id ^ 1`. `ParallelWorkspace` preallocates:
- `distance[2n]` (`std::atomic<Distance>`) and `queued[2n]` (`std::atomic<bool>`);
- per-thread `ThreadBuffer`s (`local[threads]`), each holding thread-private `updates`, `touched`, `stats`, and profiling timers so workers never contend on shared output vectors during relaxation;
- `tasks`, `frontier`, `next`, and `touched` (only visited entries in `touched` are reset between queries, keeping per-query reset $O(\text{visited})$ rather than $O(n)$).

### 4.2 Paper Baseline: OpenMP $\Delta$-Stepping with Early Termination (`et`) and Bidirectional BiDS (`bids`)

Both `et` (unidirectional) and `bids` (bidirectional) share `shared_threshold` (`src/parallel.cpp`):

1. **Threshold Stepping:** A global threshold $\theta$ starts at $0$ and advances by $\Delta$ each round, skipping empty intervals ($\theta \leftarrow \min - (\min \bmod \Delta)$, adding $\Delta$ if still $<\min$).
2. **Task Decomposition (`append_tasks`):** Active frontier entries with $d \le \theta$ are split into edge-range tasks of at most `edge_grain = 1024` edges per task (`{id, begin, end}`). Splitting adjacency lists into edge chunks prevents a single high-degree hub from stalling one thread. Remaining frontier entries ($d > \theta$) stay in `next` with `queued[id] = true`.
3. **Parallel Relaxation (`relax_tasks`):** If `threads > 1`, total frontier edge work $\ge$ `parallel_threshold` (`2048`), and `tasks.size() > 1`, an OpenMP parallel region runs `#pragma omp for schedule(dynamic, chunk)` with `chunk = clamp(tasks.size() / (4 * threads), 1, 16)`; smaller frontiers run serially on `local[0]` to avoid OpenMP fork/join overhead.
4. **Synchronisation and Meeting Condition:** Each edge relaxation computes `candidate = add_distance(du, w)` and updates `distance[id]` via a sequentially consistent CAS loop (`write_min`). On success:
   - For `bids`, `lower_mu(mu, add_distance(candidate, distance[id ^ 1].load()))` atomically lowers the best meeting distance $\mu$; for `et`, `lower_mu(mu, candidate)` is called when `v == target`. Sequential consistency on both `distance` CAS and opposite-side `load()` guarantees that concurrent forward and backward discoveries cannot both miss their meeting.
   - **Pruning:** A vertex is pruned if $d \ge \mu$ (`et`) or $d \ge \lceil \mu / 2 \rceil$ (`mu / 2 + mu % 2` for `bids`, avoiding odd-distance and overflow bugs).
   - **Deduplication and Merge:** Unpruned updates are deduplicated via `!queued[id].exchange(true)` and appended to `local.updates`. After the parallel region joins, prefix offsets over `local[i].updates.size()` copy all thread buffers into `next` (in parallel when `next.size() > 8192`).

```text
Algorithm 1: Shared-Threshold BiDS (src/parallel.cpp :: shared_threshold)
Input: Graph G, Query(s, t), delta, edge_grain=1024, parallel_threshold=2048
1. distance[2s] <- 0; distance[2t+1] <- 0; mu <- INF; theta <- 0
2. frontier <- {2s, 2t+1}
3. while frontier is not empty:
4.   min_d <- min_{id in frontier, not pruned(distance[id], mu)} distance[id]
5.   if min_d == INF: break
6.   theta <- advance_theta(theta, min_d, delta)
7.   tasks <- empty; next <- empty
8.   for id in frontier (unpruned):
9.     if distance[id] <= theta: append_tasks(G, id, edge_grain) -> tasks
10.    else: queued[id] <- true; next.push_back(id)
11.  relax_tasks(tasks, parallel if work >= 2048)  // dynamic schedule; CAS write_min + lower_mu
12.  prefix-offset merge local[*].updates into next
13.  frontier <-> next
14. return mu
```

### 4.3 C1: Work-Balanced Bidirectional $\Delta$-Stepping (`balanced`, `src/parallel.cpp`)

Standard `bids` advances both directions to the same threshold $\theta$ and prunes at $\lceil \mu/2 \rceil$, which wastes work on scale-free graphs when one endpoint lies in a dense core and explodes while the other side has a tiny frontier. C1 (`balanced_buckets`) replaces the shared $\theta$ with independent `std::map<Distance, vector<FrontierItem>>` bucket maps `buckets[0]` (forward) and `buckets[1]` (backward), keyed by bucket index $\lfloor d / \Delta \rfloor$:

- **Radius-Sum Stopping Rule:** At the start of each outer step, stale entries at the head of both maps are removed (`clean_first_bucket`). Each side's lower-bound radius is `radius[side] = buckets[side].begin()->first * delta`. Search terminates as soon as `radius[0] + radius[1] >= mu` (or either map is empty).
- **Edge-Volume Balancing:** `bucket_volume` sums out-degrees of vertices in each side's minimum bucket (in parallel if $\ge 4096$ items) and selects the side with **smaller** frontier edge volume (alternating on ties).
- **Full Bucket Closure (Correctness Condition):** The chosen bucket is closed completely—including all same-bucket relaxations—before recomputing `radius[side]` or switching sides. Within `relax_tasks`, pruning uses `add_distance(d, radius[1 - side]) >= mu` instead of $\lceil \mu/2 \rceil$.

```text
Algorithm 2: C1 Work-Balanced Bidirectional Search (src/parallel.cpp :: balanced_buckets)
1. buckets[0][0] <- {(2s, 0)}; buckets[1][0] <- {(2t+1, 0)}; mu <- INF
2. while true:
3.   clean_first_bucket(buckets[0]); clean_first_bucket(buckets[1])
4.   if buckets[0].empty() or buckets[1].empty(): break
5.   radius[0] <- buckets[0].min_key * delta; radius[1] <- buckets[1].min_key * delta
6.   if mu != INF and radius[0] + radius[1] >= mu: break
7.   side <- (volume(buckets[0].min) <= volume(buckets[1].min)) ? 0 : 1  // alternate on tie
8.   b <- buckets[side].min_key
9.   while buckets[side] contains key b:          // close entire bucket before switching
10.    tasks <- edge_grain splits of valid items in buckets[side][b]
11.    relax_tasks(tasks, prune using d + radius[1 - side] >= mu)
12.    insert valid local[*].updates into buckets[side][d / delta]
13. return mu
```

### 4.4 C2: Bit-Parallel Bidirectional BFS (`bitbfs`, `src/batch.cpp`)

*[Placeholder for Abbas: §4 C2 design — bit layout, meeting test, AVX2 pass.]*

### 4.5 C3: Adaptive Two-Level Batch Execution (`run_batch`, `src/batch.cpp`)

For a batch of $B$ weighted queries, `src/batch.cpp` provides three parallel policies:
- **`intra`:** Iterates over queries sequentially and runs `parallel_search` with all `threads` on each query.
- **`inter`:** Spawns `workers = min(threads, B)` OpenMP threads (`#pragma omp for schedule(runtime)`, configured via `omp_set_schedule` to `static`, `dynamic`, or `guided` with chunk 1). Each worker uses a private 1-thread workspace (`SequentialWorkspace` running bidirectional Dijkstra when `batch_kernel == "bids"`, or a 1-thread `ParallelWorkspace` running `balanced_buckets` when `batch_kernel == "balanced"`).
- **`adaptive` (C3):** Runs the `inter` phase first with a per-query edge-scan budget `work_cap` (default `20000`). Any query exceeding `work_cap` at a round/step boundary aborts cleanly (`complete = false`), sets `deferred[i] = 1`, and yields its thread to remaining batch queries. After the `inter` parallel region joins—avoiding nested OpenMP teams and thread oversubscription—every deferred query is re-executed from scratch using the full `threads` team via `parallel_search` (`out.stats.deferred_queries` records the count, and restart time is included in total runtime).

---

## §6. Experimental Setup

### 6.1 Hardware and Software Environments

| Machine | CPU | Cores / Threads | L3 Cache | RAM | OS / Environment | Compiler & Flags |
|---|---|---|---|---|---|---|
| **M1** (Abdul) | Intel Core i7-8650U @ 1.90 GHz | 4C / 8T | 8 MiB | 31 GiB | Ubuntu 24.04.4 LTS (Linux 6.17.0) | `g++ 13.3.0`, `-O3 -DNDEBUG -std=c++17 -march=native -fopenmp` |
| **M2** (Abbas) | Intel Core i5-8350U | 4C / 8T | — | — | *[Pending M2 `machine.txt`]* | `g++`, `-O3 -DNDEBUG -std=c++17 -march=native -fopenmp` |
| **M3** (Hamoud) | 13th Gen Intel Core i5-13450HX | 8C / 16T | 20 MiB | 9.7 GiB (WSL 2, `10GB` cap) | Ubuntu 24.04.4 LTS on WSL 2 (Linux 6.6.87.2) | `g++ 13.3.0`, `-O3 -DNDEBUG -std=c++17 -march=native -fopenmp` |

All runs pin OpenMP threads with `OMP_DYNAMIC=FALSE`, `OMP_PROC_BIND=spread`, and `OMP_PLACES=cores`.

### 6.2 Datasets and Query Sets

| Dataset | Source / Kind | Vertices (LCC) | Undirected Edges / Directed Arcs | Weights | Role |
|---|---|---|---|---|---|
| **RMAT-18** | Synthetic RMAT (`seed=20261205`) | 177,599 (from 262,144 raw) | 4,194,259 undirected (8,388,518 arcs) | Uniform random $\in [1, 262144]$ (+ unit copy for C2) | Cross-machine E1–E3, E5 (M1, M2, M3) + E4 (M1) |
| **soc-LiveJournal1 (`lj`)** | SNAP social network | 4,843,953 | 85,691,368 arcs | Random integer weights | Paper scale-free benchmark: E1–E5 + Orionet (M1) |
| **roadNet-CA (`roadca`)** | SNAP California road network | 1,957,027 | 5,520,776 arcs | Random integer weights | High-diameter contrast case for C1/C2: E2, E3 (M1) |

For each dataset, `ppsp prepare` extracts the largest connected component and generates 20-query sets at exact distance percentiles `p01` (nearby), `p50` (median), and `p99` (distant), plus `batch32`, `batch64`, and `batch256` query sets.

### 6.3 Measurement Protocol

Every configuration executes **1 warm-up run followed by 5 timed runs**, reporting the **median** runtime (seconds/ms). `timing_scope` covers search execution plus per-query workspace resets, scheduling, and scratch growth, excluding initial graph loading, workspace allocation, and file I/O. Thread counts sweep powers of 2 up to logical CPU count: `1, 2, 4, 8` on M1 and `1, 2, 4, 8, 16` on M3. $\Delta \in \{4096, 32768\}$ is swept in E1/E2 and the best $\Delta$ per configuration is reported. Speedup $S = T_{\text{bidijkstra}} / T_{\text{alg}}$ and efficiency $E = S / P$ are computed against sequential bidirectional Dijkstra (`bidijkstra`, $P=1$).

---

## §7. Results and Discussion (E1, E2, E4, E5)

### 7.1 E1: Thread Scaling Across Machines and Datasets

**RMAT-18 (M3 vs. M1):**

| Percentile | Algorithm | M3 1T (ms) | M3 8T (ms) | M3 8T Speedup | M3 16T (ms) | M3 16T Speedup | M1 8T (ms) | M1 8T Speedup |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| `p01` | `bidijkstra` | 730.55 | — | 1.00× | — | — | 656.73 (1T) | 1.00× |
| `p01` | `et` | 741.63 | 225.14 | 3.25× | **176.12** | **4.15×** | **276.85** | **2.37×** |
| `p01` | `bids` | 2516.52 | 598.62 | 1.22× | 1361.32 | 0.54× | 944.62 | 0.70× |
| `p01` | `balanced` (C1) | 874.86 | 235.44 | 3.10× | 332.94 | 2.19× | 329.05 | 2.00× |
| `p50` | `bidijkstra` | 840.18 | — | 1.00× | — | — | 781.29 (1T) | 1.00× |
| `p50` | `et` | 3848.26 | 870.17 | 0.97× | 889.78 | 0.94× | 1393.17 | 0.56× |
| `p50` | `bids` | 3195.20 | 709.15 | 1.19× | 751.80 | 1.12× | 1194.60 | 0.65× |
| `p50` | `balanced` (C1) | 570.07 | **175.85** | **4.78×** | 363.74 | 2.31× | **240.36** | **3.25×** |
| `p99` | `bidijkstra` | 1057.91 | — | 1.00× | — | — | 978.55 (1T) | 1.00× |
| `p99` | `et` | 4671.83 | 1362.21 | 0.78× | 1339.45 | 0.79× | 2037.07 | 0.48× |
| `p99` | `bids` | 4242.72 | 1152.10 | 0.92× | 1197.30 | 0.88× | 1813.11 | 0.54× |
| `p99` | `balanced` (C1) | 252.15 | 97.05 | 10.90× | **81.53** | **12.98×** | **118.08** | **8.29×** |

Key observations on RMAT-18:
- **C1 (`balanced`) dominates `p50` and `p99`:** On M3 at 8 threads, `balanced` reaches **4.78×** (`p50`) and **10.90×** (`p99`, rising to **12.98×** at 16T) over sequential `bidijkstra`, whereas baseline `bids` barely reaches `1.19×` (`p50`) and `0.92×` (`p99`).
- **On `p01` (nearby pairs), `et` slightly beats `balanced`** (`176.1 ms` vs `235.4 ms` on M3) because `et` terminates as soon as the nearby target is settled, avoiding backward-search setup and bucket-map maintenance.
- **Hyper-threading beyond physical cores (8T $\to$ 16T on M3):** Efficiency $E = S/P$ drops sharply at 16T (e.g., `balanced` `p50` slows down from `175.85 ms` at 8T to `363.74 ms` at 16T; `bids` `p01` slows from `598.62 ms` to `1361.32 ms`) due to SMT contention on shared CAS/atomic traffic and OpenMP barrier overhead across 16 logical threads.

**soc-LiveJournal1 (M1, 8 threads):**
On the 4.84M-vertex `lj` graph, C1 (`balanced`) achieves dramatic speedups over `bidijkstra`:
- `p01`: `178.90 ms` vs `27,704.77 ms` (**154.86×**, $E = 19.36$); `et` reaches `4,250.99 ms` (`6.52×`), `bids` `24,030.75 ms` (`1.15×`).
- `p50`: `202.91 ms` vs `21,856.32 ms` (**107.71×**, $E = 13.46$); `bids` reaches `16,098.43 ms` (`1.36×`), `et` `40,255.63 ms` (`0.54×`).
- `p99`: `136.19 ms` vs `86,267.20 ms` (**633.42×**, $E = 79.18$); `bids` reaches `58,050.91 ms` (`1.49×`), `et` `94,679.85 ms` (`0.91×`).

**roadNet-CA (M1 contrast case, 8 threads):**
On the high-diameter, low-degree road network (`roadca`), `balanced` achieves only **1.05×** (`p01`: `17.49 ms` vs `18.33 ms`), **1.50×** (`p50`: `1,475.00 ms` vs `2,212.09 ms`), and **1.62×** (`p99`: `3,567.37 ms` vs `5,779.86 ms`). Because road networks have small frontiers per $\Delta$-bucket, most rounds fall below `parallel_threshold = 2048` or pay OpenMP synchronization overhead without enough parallel work.

*(Note: Optional `m3 lj` was not run; M3 focused on RMAT-18 as specified in `TEAM_GUIDE.md`.)*

### 7.2 E2: Work Reduction (Edges Scanned)

C1's speedups on scale-free graphs come primarily from **work reduction** rather than raw thread scaling alone:
- **RMAT-18 `p99` (M3, 8T):** `bidijkstra` scans `90.71M` edges, `bids` scans `545.83M` (6.0× *more* than `bidijkstra` due to $\Delta$-stepping re-relaxations and unbalanced hub expansion), `et` scans `682.40M`, whereas `balanced` scans only **`26.88M`** edges (**3.4× fewer than `bidijkstra`**, **20.3× fewer than `bids`**). On `p50`, `balanced` scans `81.01M` vs `481.30M` (`bids`).
- **LiveJournal `p99` (M1, 8T):** `bidijkstra` scans `1.601B` edges, `bids` scans `4.091B`, and `balanced` scans only **`5.67M`** edges—a **282× reduction vs. `bidijkstra`** and **722× reduction vs. `bids`**. Because `balanced` always expands the smaller-volume frontier, it avoids expanding a high-degree hub until the opposite side's radius-sum bound closes the search.
- **roadNet-CA `p99` (M1, 8T):** `balanced` scans `73.13M` edges vs `81.41M` (`bids`) and `81.06M` (`bidijkstra`)—only a **10% reduction**, explaining why road networks do not see the scale-free work collapse.

### 7.3 E4: Batch Scheduling and C3 Adaptive Policy (`batch64`, M1)

| Dataset / Kernel | Policy (8T) | Median Time (ms) | Edges Scanned | Parallel Rounds |
|---|---|---:|---:|---:|
| **RMAT-18** (`bids` kernel) | `bidijkstra` (1T) | 2,599.97 | 249.55M | 0 |
| **RMAT-18** (`bids` kernel) | `inter` (`bids`, 4T / 8T) | 1,328.67 / 1,415.95 | 249.55M | 0 |
| **RMAT-18** (`bids` kernel) | `intra` (`bids`, 8T) | 4,885.46 | 1,720.24M | 1,025 |
| **RMAT-18** (`bids` kernel) | `adaptive` ($T=8192$, `static`, 8T) | 4,631.84 | 1,739.59M | 941 |
| **LiveJournal** (`balanced`) | `bidijkstra` (1T) | 148,670.16 | 3,267.03M | 0 |
| **LiveJournal** (`balanced`) | `inter` (`balanced`, 8T) | **328.81** | 30.11M | 0 |
| **LiveJournal** (`balanced`) | `intra` (`balanced`, 8T) | 567.55 | 30.00M | 999 |
| **LiveJournal** (`balanced`) | `adaptive` ($T=512$, `static`, 8T) | 581.08 | 31.60M | 1,414 |

**Honest negative result and explanation:** On a 64-query batch at 8 threads, `inter` outperforms both `intra` and `adaptive` on both RMAT-18 (`1.42 s` vs `4.63 s`) and LiveJournal (`328.8 ms` vs `581.1 ms`).
1. With 64 queries and 8 threads, `inter` already saturates all 8 workers with zero OpenMP barrier overhead per $\Delta$-bucket.
2. Under `adaptive` (`work_cap = 20000`), all 64 queries exceed `work_cap` (`deferred_queries = 64`), abort, and restart from scratch in the intra-query phase—paying both the wasted `inter` prefix (`~1.6M` extra edges on LiveJournal) and `999–1414` intra-query barriers. On RMAT-18 with `batch_kernel = bids`, `inter` runs `bidijkstra` (`249.6M` edges) whereas `adaptive`'s deferred phase runs `bids` (`1.73B` edges, ~7× more work). Varying `parallel_threshold` ($T \in \{512, 2048, 8192\}$) and OpenMP schedule (`static`, `dynamic`, `guided`) changes `adaptive` runtime by less than 12% (`581–657 ms` on `lj-e4`).

### 7.4 E5: Bottleneck Profiling Breakdown

| Machine / Dataset | Algorithm | Rounds | Parallel Rounds | Median Frontier Edges | Max Frontier Edges | Relaxation (s) | Merge (s) | Merge Share |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| **M3 RMAT-18** | `bids` | 618 | 511 | 296,501 | 8,302,423 | 6.820 | 0.446 | 6.1% |
| **M3 RMAT-18** | `balanced` | 627 | 488 | 134,088 | 7,469,925 | 3.908 | 0.144 | 3.5% |
| **M3 RMAT-18** | `adaptive` | 702 | 480 | 61,577 | 7,645,895 | 4.489 | 0.171 | 3.7% |
| **M3 RMAT-18** | `bitbfs` | 4 | 2 | 247,896 | 717,432 | 0.046 | 0.001 | 1.4% |
| **M1 RMAT-18** | `bids` | 624 | 514 | 263,273 | 8,305,185 | 11.593 | 0.021 | 0.2% |
| **M1 RMAT-18** | `balanced` | 630 | 488 | 127,766 | 7,684,578 | 7.584 | 0.235 | 3.0% |
| **M1 LiveJournal** | `bids` | 1,358 | 1,091 | 300,740 | 29,721,870 | 78.001 | 0.233 | 0.3% |
| **M1 LiveJournal** | `balanced` | 1,470 | 519 | 529 | 358,051 | 0.329 | 0.026 | 7.4% |
| **M1 LiveJournal** | `bitbfs` | 10 | 8 | 73,564 | 1,167,989 | 0.038 | 0.084 | **68.9%** |

E5 explains the scaling behavior directly:
- For weighted `bids` and `balanced`, **relaxation (CAS updates and memory latency)** accounts for **92.6%–99.8%** of profiled time (`merge_share` is only `0.2%–7.4%`), and on LiveJournal `balanced` shrinks the median frontier from `300,740` edges (`bids`) down to just **`529` edges** (with `519` of `1,470` rounds parallelized).
- Conversely, for unweighted `bitbfs` (C2) on LiveJournal, `merge_share` jumps to **68.9%** (`0.084 s` merge vs `0.038 s` relaxation), explaining why bit-parallel BFS is bottlenecked by frontier bitset merging rather than edge scanning.

---

## §8. Conclusion, References, AI Disclosure, and Member Contributions

### 8.1 Conclusion

We implemented and evaluated parallel point-to-point shortest-path (PPSP) algorithms in C++17/OpenMP based on Dong et al. (SPAA 2025), along with three extensions: C1 (edge-volume-balanced bidirectional $\Delta$-stepping), C2 (AVX2 bit-parallel bidirectional BFS), and C3 (two-level adaptive batching). Across RMAT-18 (M1, M3) and `soc-LiveJournal1` (M1), C1 (`balanced`) delivers the largest practical gains—achieving **10.90×–12.98×** speedup on RMAT-18 `p99` (M3) and **107.7×–633.4×** on `soc-LiveJournal1` (M1) by reducing edges scanned by **20×–722×** compared to baseline `bids`. Honest negative results show that: (1) on high-diameter road networks (`roadNet-CA`), C1 offers only **1.05×–1.62×** speedup due to small per-bucket frontiers; (2) hyper-threading beyond physical cores (16T vs 8T on M3) degrades `p01`/`p50` latency; and (3) for 64-query batches on 8 threads, pure `inter`-query parallelism outperforms C3 `adaptive` because 64 queries already saturate the CPU without paying `work_cap` restart overhead.

### 8.2 References

1. X. Dong, R. Li, Y. Gu, and Y. Sun, "Parallel Point-to-Point Shortest Paths," *ACM Symposium on Parallelism in Algorithms and Architectures (SPAA)*, 2025. arXiv:2506.16488.
2. Orionet reference implementation: `github.com/ucrparlay/Orionet` (pinned in `external/ORIONET_SOURCE.txt`).
3. J. Leskovec and A. Krevl, "SNAP Datasets: Stanford Large Network Dataset Collection" (`soc-LiveJournal1`, `roadNet-CA`), http://snap.stanford.edu/data.

### 8.3 AI Disclosure

- The Milestone 2 proposal was drafted with **Claude** assistance.
- The C++17/OpenMP implementation (`src/`) was written with **OpenAI Codex** assistance (as documented in source headers).
- Experiment automation scripts, dataset preparation, and post-milestone fixes were developed with **Claude Code** assistance.
- All code, measurements, and report text were verified by the team members, who remain responsible for all content.

### 8.4 Member Contributions

- **Abdul Hadi (M1):** Core C++17/OpenMP implementation, Orionet adapters, test/sanitizer suite, and M1 experiments (`rmat18`, `lj`, `roadca`, E4, Orionet comparison); overall review and debugging.
- **Hamoud Ur Rehman (M3):** GitHub repository management, M3 (`i5-13450HX`, WSL 2) E1–E3 & E5 experiments on RMAT-18, and report §4 (baseline, C1, C3), §6, §7 (E1, E2, E4, E5), and §8.
- **Abbas Raza (M2):** M2 (`i5-8350U`) experiments, `README.md`, report §1–3, §4 (C2), §5, §7 (E3 and Orionet comparison), and presentation slides.
