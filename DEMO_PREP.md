# Demo and viva prep (personal note: not committed, not in the ZIP)

The demo is worth 10 marks under "Demo + Presentation". You have 5 minutes to present and defend, and any member can be asked to explain or change code.

---

## 1. The 30-second pitch

> We took Dong et al., SPAA 2025: parallel point-to-point shortest paths. We reimplemented their two parallel ideas, early termination and bidirectional search with μ/2 pruning on Δ-stepping, in C++17/OpenMP, and added three contributions:
> - **C1**, balanced bidirectional stepping;
> - **C2**, a bit-parallel batch BFS answering 32 queries per 64-bit word;
> - **C3**, adaptive batch scheduling.
>
> Every timed answer was checked against Dijkstra. On LiveJournal, C1 is 108× faster than sequential bidirectional Dijkstra and 34–66× faster than the authors' own code on the same laptop. It mostly wins by scanning about 55× fewer edges. The authors' code is 2× faster than our version of *their* algorithm. Our ideas help little on road networks, and C3 didn't help.

---

## 2. Concepts, explained simply

### The problem: point-to-point shortest path (PPSP)
- One source s and one target t; we want only dist(s, t).
- Plain Dijkstra explores outward from s in order of distance until it settles t. On a social graph that often means touching most of the graph.

### Sequential bidirectional Dijkstra (BiDijkstra)
- Run Dijkstra from s (forward) and from t (backward, which is the same thing on an undirected graph).
- **μ** = the best s→t path seen so far: the smallest `df(v) + db(v)` over vertices v reached by both sides.
- Stop when `top_f + top_b ≥ μ`, where top is the smallest unsettled distance on each side. No undiscovered path can be shorter.
- It's our **speed-up baseline**. We chose it because it's the strongest sequential method, much faster than plain Dijkstra.

### Δ-stepping (the parallel engine)
- Dijkstra is sequential: one vertex at a time.
- Δ-stepping puts vertices in **buckets of width Δ** by distance and relaxes **all vertices of the current bucket in parallel**.
- **Δ trade-off:**
  - small Δ means many tiny rounds: little parallelism, Dijkstra-like;
  - large Δ means few big rounds, but vertices get relaxed again and again: wasted work, Bellman-Ford-like.
- We tested Δ = 4096 (2^12) and 32768 (2^15); edge weights are 1 to 2^18.

### The paper's ideas
- **ET (early termination):** Δ-stepping from s; prune any vertex with `d ≥ μ` and stop when nothing below μ is left.
- **BiDS:** Δ-stepping from both s and t, sharing one threshold θ.
  - **Prune a vertex when its distance is ≥ ⌈μ/2⌉.**
  - **Why the μ/2 pruning is correct:** any path shorter than μ has a "middle" point. Its first half is shorter than μ/2 from s, and its second half is shorter than μ/2 from t. So each search only needs to explore up to μ/2 to meet in that middle. Anything farther can't be part of a better path.
  - Code: `pruned()` in `src/parallel.cpp`, `d >= mu/2 + mu%2`.

### C1: balanced bidirectional stepping (`balanced_buckets` in `src/parallel.cpp`)
- **Problem with BiDS:**
  - Both directions advance by the same Δ threshold, even when one side is much more expensive. On a social graph, the side that hits a hub explodes.
  - Δ-stepping also re-relaxes vertices.
  - Result: BiDS scans **2.6–6.3× more edges** than sequential BiDijkstra.
- **C1's three changes:**
  1. **Separate buckets per direction.** Each side has its own radius r_f and r_b: everything closer than r is final.
  2. **Expand the cheaper side.** Each step closes one bucket on the side whose next bucket has **fewer edges**. That keeps both search balls small, and two small balls are far cheaper than two big ones.
  3. **An exact stop rule:** stop when `r_f + r_b ≥ μ`. Prune when `d + r_other ≥ μ`. These are the classic bidirectional Dijkstra rules, applied to Δ-buckets.
- **Effect on LiveJournal (median-distance queries):**
  - C1 scans **11.2 M edges**; BiDijkstra scans 626 M (**55×**) and BiDS 2,045 M (**~180×**).
  - Time at 8 threads: C1 **0.203 s**, BiDijkstra 21.9 s (**108×**), BiDS 16.1 s (**79×**).
  - Of the 108×, about **61× comes from the algorithm** (C1 on 1 thread, 0.359 s) and about **1.77× from threads**.
- **Where it doesn't help:**
  - roadNet-CA: 1.5×, because roads have no hubs to avoid;
  - RMAT p50: C1 scans about as many edges as BiDijkstra, so its 3.3× there comes from threads.

### C2: bit-parallel bidirectional batch BFS (`bit_batch_search` in `src/batch.cpp`)
- For **unweighted** graphs (hop distance), answering many queries at once.
- **Layout:** each vertex has three 64-bit words: `seen`, `current` (this level's frontier) and `next`.
  - **Bit i (0–31)** = query i's forward search; **bit 32+i** = query i's backward search.
  - One pass over the edges therefore advances **32 queries in both directions**.
- **Propagate:** for a frontier vertex u, `fresh = bits(u) & ~seen[v]` and `next[v] |= fresh`, using an atomic OR when running in parallel.
- **Meeting test:** `seen & (seen >> 32)` has bit i set when some vertex was reached by both the forward and the backward search of query i. The distance is then `level_f + level_b`.
- **Only one side advances per level.** Advancing both before testing would miss odd-length paths.
- **AVX2** updates 4 words at a time in the commit step.
- **Wins:** **72–154× faster than one-way sequential BFS** on RMAT-18 and LiveJournal (about 10 levels), and about 11–14× faster than one-way MS-BFS.
- **But be honest:** most of that comes from searching from both ends. A plain *sequential bidirectional* search is already ~27–28× faster than one-way BFS; **C2 adds only 2.2–3.0× on top** (32-query batches: RMAT-18 20.1 ms → 6.6 ms, LiveJournal 0.63 s → 0.29 s). Measured in `results/m1/c2-bidir-check/`.
- **Loses on roads, 6.3× slower:**
  - each level sweeps **all n vertices** three times, two of them single-threaded;
  - roadNet-CA needs 711 levels;
  - so the sweeps dominate, and extra threads don't help (Amdahl's law).

### C3: adaptive batch scheduling (`run_batch` in `src/batch.cpp`)
- **inter** = one query per thread (`schedule(dynamic)`). Good for many light queries.
- **intra** = all threads work on one query at a time. Good for a few heavy queries.
- **adaptive** = run inter first with a **work cap** (20,000 edges per query); queries that hit the cap are **deferred** and rerun with intra.
- **Result: no gain.** On our graphs, almost every query exceeded 20,000 edges, so everything was deferred and the capped work was wasted.
- Honest fix: set the cap from sample queries, and resume deferred queries instead of restarting them.

### Course concepts we used (say these words)
| Concept | Where |
|---|---|
| Shared-memory parallelism, OpenMP `parallel for` | every parallel kernel |
| **Dynamic scheduling / load balancing** | `schedule(dynamic)`; hub vertices split into tasks of ≤1,024 edges |
| **Granularity control** | frontiers under 2,048 edges run serially, avoiding fork-join cost |
| **Atomics / lock-free updates** | CAS-based `write_min` on distances, atomic min on μ, `fetch_or` in C2 |
| **Avoiding races and contention** | per-thread buffers merged with prefix-sum offsets; queued flags remove duplicates |
| **Data vs task parallelism** | intra (inside a query) vs inter (across queries) in C3 |
| **SIMD / bit-level parallelism** | C2: 32 queries per word, AVX2 commit |
| **CSR graph representation** | `src/graph.cpp`: offset, neighbor and weight arrays; forward and backward distances interleaved as `2v + side` |
| **Amdahl's law, memory-bound kernels** | why thread scaling is ~1.8× and C2 doesn't scale |

### How we know it's correct
- Unit tests compare against **Floyd–Warshall**: 184,873 distances, on 1/2/4/8 threads, including exhaustive small unit graphs and SIMD edge cases.
- **Every timed run verified** its answers against Dijkstra (or BFS for unit weights): 0 failures.
- AddressSanitizer + UndefinedBehaviorSanitizer (`make sanitize`); ThreadSanitizer with Archer (`make tsan`).

---

## 3. Demo script (i7 laptop, about 4 minutes)

Before the demo:
```bash
cd ~/"pdc project"
export OMP_DYNAMIC=FALSE OMP_PROC_BIND=spread OMP_PLACES=cores
make native            # do this BEFORE the demo (takes ~30 s)
```
Close the browser and other heavy apps; plug in the charger.

**Step 1: compile and tests (correctness).** About 5 s.
```bash
make && make test
```
Expected output: 7 `PASS` lines, including `PASS 184873 independently checked distances; AVX2=1`.

**Step 2: tiny hand graph, with answers you can check by eye.**
```bash
./build/ppsp --graph data/hand.graph --queries data/hand.queries --algorithm balanced --threads 4 --verify
```
Expected output: distances `10, 12, INF, 0, 10, 10`, then `balanced: … verified`. `INF` means unreachable, and query 3→3 gives 0. You can open `data/hand.graph` and trace the path by hand.

**Step 3: real graph, the headline result (LiveJournal, 4.8 M vertices, 20 median-distance queries).** Graph loading takes ~30 s per command, so talk while it loads.
```bash
G=~/pdc-data/lj/weighted
./build/ppsp-native --graph $G/graph.txt --queries $G/p50.queries --algorithm balanced --threads 8 --delta 4096 --repeat 1 --warmup 0
./build/ppsp-native --graph $G/graph.txt --queries $G/p50.queries --algorithm bids     --threads 8 --delta 4096 --repeat 1 --warmup 0
```
Measured just now:

| Run | Median | Wall time, including loading |
|---|---|---|
| C1 | ~0.31 s | ~35 s |
| BiDS | ~18.5 s | ~53 s |

Say: "Same queries, same threads. C1 is about 60× faster than the paper's BiDS here, because it scans about 180× fewer edges."

Optional, takes about 2 minutes: `--algorithm bidijkstra --verify` (no `--threads`/`--delta`) shows the sequential baseline at ~23 s and verifies all 20 answers. That's 0.31 s vs 23 s, about 75×, live.

**Step 4: C2 batch BFS (RMAT-18, unit weights, 32 queries).**
```bash
U=~/pdc-data/rmat18/unit
./build/ppsp-native --graph $U/graph.txt --queries $U/batch32.queries --unit --algorithm bfs    --verify
./build/ppsp-native --graph $U/graph.txt --queries $U/batch32.queries --unit --algorithm bitbfs --threads 4 --verify
```
Measured just now: BFS ~0.63 s and C2 ~0.007 s (about 90×), both `verified`; each takes ~4–7 s of wall time.

**Step 5: show the evidence.** Open `docs/report/report.html` in a browser: interactive figures, with all raw data in `results/`. Point at Figure 3 (the authors' code vs ours) and Table 1.

**If something fails live:** say "every timed run is in `results/` with its verification flag" and open `results/m1/lj/E1-E2-p50.csv`.

---

## 4. Numbers to remember

| What | Number |
|---|---|
| C1 vs sequential BiDijkstra, LiveJournal p50, 8 threads | **108×** (21.9 s → 0.203 s) |
| … from the algorithm vs from threads | **61×** × **1.77×** |
| C1 edges vs BiDijkstra / vs BiDS | **55× / ~180× fewer** |
| C1 vs the authors' BiDS (Orionet), same laptop | **34–66×** faster |
| The authors' BiDS vs our BiDS | theirs **1.8–2.1×** faster |
| C1 in a 32-query batch vs the authors' best | **~150×** (0.17 s vs 25.8 s); their Multi-BiDS took 56.9 s |
| C2 vs one-way sequential BFS, RMAT and LiveJournal | **72–154×** |
| C2 vs sequential bidirectional search (same batches) | **2.2–3.0×** only |
| C1 fastest method | in **8 of 9** graph × distance classes (ET wins nearby RMAT-18 pairs) |
| C2 on roadNet-CA | **6.3× slower** (711 levels) |
| C1 on roadNet-CA | **1.5×** |
| C3 | **no gain** |
| Machines | i7-8650U (4 cores / 8 threads), i5-13450HX (10 cores / 16 threads) |
| Graphs (largest connected component) | RMAT-18 (178 K vertices, 4.2 M edges), LiveJournal (4.8 M vertices, 42.8 M edges), roadNet-CA (2.0 M vertices, 2.8 M edges) |
| Correctness | 184,873 test distances; 0 unverified timed runs |

---

## 5. Likely viva questions with short answers

**Q: Is 108× a parallel speedup?**
No. About 61× is algorithmic (fewer edges) and 1.77× is from 8 threads. We report self-relative speedup separately in Table 1, so we don't hide that.

**Q: Then why not just write a sequential balanced search?**
Fair point. Sequential BiDijkstra already alternates sides by distance, and adding C1's edge-volume rule to it would probably capture much of the 61×. We didn't run that ablation; the report says so. C1's parallel contribution is making that balancing work with Δ-buckets and many threads.

**Q: Why do threads give only ~1.8×?**
After pruning there's little work: C1 scans only 11 M edges for 20 queries. The kernel is memory-bound (random reads of the distance array), the i7 has only 4 physical cores, and every bucket needs a barrier. Small frontiers run serially on purpose (the 2,048-edge threshold).

**Q: Why is the authors' BiDS faster than yours?**
Same algorithm, better engineering. It's already faster on 1 thread, so the gap is per-edge cost:
- local queues that keep expanding nearby vertices inside one round;
- a pull-before-push step;
- 32-bit distances and edges stored as {neighbor, weight} pairs, so less memory traffic;
- a hashbag frontier and ParlayLib's work-stealing scheduler.

**Q: Is the comparison with Orionet fair?**
Yes:
- their unmodified code at a pinned commit;
- same graph file, queries, laptop, CPU pinning and Δ sweep;
- both programs' answers verified.

The early "12–28×" pilot wasn't equal, so we excluded it.

Limits: one graph (LiveJournal), one 4-core machine, and their code is built for 96 cores.

**Q: Orionet uses 32-bit distances. Could they overflow?**
We ran their code in a range-checked mode, and every answer was verified against ours.

**Q: Why is μ/2 pruning correct?** See the BiDS section above: a better path has a middle point within μ/2 of both ends, so both searches reach it.

**Q: Why is C1's stop rule correct?**
Everything closer than r_f from s and r_b from t is final. A path shorter than μ would need a vertex with `df < r_f` and `db < r_b`, so it would have been seen by both sides, and μ would already be that small. Once `r_f + r_b ≥ μ`, no such path is left.

**Q: How do you prevent data races?**
- Distances are updated only by atomic compare-and-swap minimum, and μ by atomic minimum.
- Each thread writes its own buffer; buffers are merged after the barrier using prefix sums.
- C2 uses an atomic OR only on `next`.
- ThreadSanitizer (with Archer for OpenMP) was clean.

**Q: Isn't C2's 72–154× just from searching both ends?**
Mostly, yes. BFS is one-way. Against sequential bidirectional Dijkstra on the same 32 queries, C2 is only 3.0× faster on RMAT-18 and 2.2× on LiveJournal. That 2–3× is the real gain from bit-packing 32 queries, and the report and slides say so.

**Q: Why does C2 need unit weights?** BFS levels equal hop distance only when every edge weight is 1. Weighted graphs need Dijkstra or Δ-stepping.

**Q: Why is C2 slow on roads, and how would you fix it?** Every level sweeps all vertices, and roads need 711 levels. The fix is to track only the touched vertices (a sparse frontier); it's in our future work.

**Q: Why did C3 fail?** The fixed 20,000-edge cap was too small for our graphs, so it deferred everything. Fixes: set the cap from sample queries, and resume deferred queries instead of restarting them.

**Q: What did you exclude, and why?**
- A* (our graphs have no coordinates);
- the vertex-cover batch method;
- ρ-stepping;
- distributed memory.

Also, roadNet-CA replaced the DIMACS road graph, which wasn't available.

**Q: How did you choose Δ?**
We swept 2^12 and 2^15 for every method and report each method's best. The RMAT batch-throughput test ran only at 2^15, which disadvantages C1; that's listed as a limitation.

**Q: How did you use AI?** The team designed and drafted the code and implementation; OpenAI Codex and Claude Code assisted in the coding. Claude Code also helped with fixes, the experiment scripts and the report generator. It's disclosed in the report, README and source headers.

**Q: Where is X in the code?**

| Thing | File |
|---|---|
| CSR graph | `src/graph.cpp` |
| Baselines | `src/sequential.cpp` |
| ET, BiDS (`shared_threshold`), C1 (`balanced_buckets`) | `src/parallel.cpp` |
| C2 (`bit_batch_search`), C3 (`run_batch`) | `src/batch.cpp` |
| Command-line interface | `src/main.cpp` |
| Tests | `tests/test_ppsp.cpp` |

---

## 6. Slides

The slides are `docs/presentation/presentation.pdf` (7 slides, about 40 s each in a 5-minute talk):
1. Title and three headline numbers.
2. The paper's idea: two half-size balls.
3. Scope, and the C1/C2/C3 ideas.
4. One OpenMP round, correctness and setup.
5. Single-query results: 108× = 61× × 1.77×.
6. The authors' code, C2 and C3.
7. Limitations and conclusion.

Every number on them is generated from `results/` by `scripts/build_slides.py`.

## perf demo (F3), about 1 minute
Run `sudo sysctl kernel.perf_event_paranoid=1` first. On RMAT-18 (loads in seconds):
```
perf stat -e cycles,instructions,cache-misses ./build/ppsp --graph ~/pdc-data/rmat18/weighted/graph.txt --queries ~/pdc-data/rmat18/weighted/p50.queries --algorithm bids --threads 8 --repeat 1 --warmup 0
perf record -F 1999 -o /tmp/p.data ./build/ppsp --graph ~/pdc-data/rmat18/weighted/graph.txt --queries ~/pdc-data/rmat18/weighted/p50.queries --algorithm bids --threads 8 --repeat 1 --warmup 0 && perf report -i /tmp/p.data --stdio --sort symbol | head -20
```
Say: relax_tasks (edge relaxation) is the hotspot, libgomp is threads waiting at barriers, IPC is low (~0.4) because most loads miss cache. On LiveJournal (report Appendix A.6) BiDS moves 20.5 GB/s, equal to the 20 GB/s STREAM bandwidth, so it is on the Roofline memory roof; more cores can't help, scanning fewer edges (C1) can.
