# Final demo script, Group PDC X34 (not in the ZIP)

Plan: about **5 minutes of slides**, about **4 minutes of live demo**, then questions. Every part below names the rubric item it earns, so we hit all of them on purpose.

Speakers follow the contributions table in the report (page 7):
- **Abdul:** paper baseline, C1, the comparison with the authors' code, perf.
- **Abbas:** C2.
- **Hamoud:** C3 and testing.

Anyone can be asked about anything (F4), so everyone reads section 4.

---

## 0. Before walking in (5 minutes)

```bash
sudo sysctl kernel.perf_event_paranoid=1      # perf is blocked again after every reboot
cd ~/"pdc project"
export OMP_DYNAMIC=FALSE OMP_PROC_BIND=spread
make && make test                              # warm the build once
```

Then:
- Plug in the charger and close the browser and other heavy apps.
- Open `docs/presentation/presentation.pdf` full screen.
- Open `docs/report/report.pdf` at **Appendix A.6** (perf and Roofline) and keep it in a second window.
- Use a terminal with large text.

---

## 1. Slides: who says what (about 5 minutes)

### Slide 1: title (Abdul, 20 s) → A2
"We took Dong et al., SPAA 2025, *Parallel Point-to-Point Shortest Paths*. We rebuilt their parallel bidirectional search from scratch in OpenMP, added three ideas of our own, and measured them against the authors' own code. The headline: our C1 is 108× faster than sequential bidirectional Dijkstra on LiveJournal and 34 to 66× faster than the authors' BiDS on the same laptop, and every answer was checked."

### Slide 2: the paper (Abdul, 45 s) → A2, A3
"The problem is the shortest distance between one source s and one target t. The paper's engine is Δ-stepping: vertices go into buckets of width Δ, and a whole bucket is relaxed in parallel. On top of that come two ideas:
- **early termination**, which stops when t is final;
- **bidirectional search**, which searches from s and t together and keeps μ, the best path found so far.

The key rule: a vertex at distance μ/2 or more is pruned. Any shorter path has a middle point within μ/2 of both ends, so both searches still reach it. Two balls of radius μ/2 hold far less of the graph than one ball of radius μ. That's the whole gain. The paper shows 2.9× over GraphIt on 96 cores."

### Slide 3: scope and our ideas (Abdul → Abbas → Hamoud, 60 s) → A2, B1, B4
- **Abdul:** "We wrote ET and BiDS ourselves in C++17 and OpenMP. The authors' code is linked unmodified, only to compare against. We left out A*, because our graphs have no coordinates, and also vertex-cover batching, ρ-stepping and distributed memory. My idea is **C1**. The paper's BiDS moves both sides by one shared threshold, so if one side hits a hub, that side explodes. C1 gives each side its own buckets, always expands the side with fewer edges, and stops exactly when r_s + r_t ≥ μ."
- **Abbas:** "**C2** answers 32 unweighted queries at once. Each vertex has a 64-bit word: bits 0–31 are the forward searches, bits 32–63 the backward ones. One scan of an edge advances all 32 queries in both directions. Two searches meet where `seen & (seen >> 32)` is non-zero."
- **Hamoud:** "**C3** schedules batches. It first runs one query per thread under a work cap, and any query that goes over the cap is rerun with all threads."

### Slide 4: one OpenMP round and correctness (Hamoud, 50 s) → B1, B3, C1, C2, D1
"One round works like this:
1. Take the current bucket's vertices from both directions.
2. Cut their edges into tasks of at most 1,024 edges, so a hub is shared across threads.
3. Run `omp for schedule(dynamic)`.
4. Update distances with a compare-and-swap minimum, and μ with an atomic minimum, so there are no locks.
5. Each thread writes its own buffer, and we merge the buffers with prefix sums.

Frontiers under 2,048 edges run serially, so we don't pay fork-join cost for tiny rounds.

For correctness, 184,873 test distances were checked against Floyd–Warshall or BFS on 1 to 8 threads. Every timed run in the report was checked against Dijkstra, and none was wrong. Address, UB and Thread sanitizers pass.

Setup: an i7-8650U and an i5-13450HX, GCC 13.3 with -O3 and -march=native, median of 5 runs after a warm-up, on three graphs: RMAT-18, LiveJournal and roadNet-CA."

### Slide 5: single-query results (Abdul, 45 s) → D3, B4
"C1 is the fastest method in 8 of 9 graph and distance classes. On LiveJournal it is 108× faster than sequential bidirectional Dijkstra, but we split that honestly: 61× comes from the algorithm and 1.77× from 8 threads. The right chart shows why: C1 scans 11 million edges where the sequential search scans 626 million and the paper's BiDS 2 billion. Table 1 in the report gives each method's own speedup and efficiency. On roads the gain is only 1.05 to 1.6×, because there are no hubs to avoid."

### Slide 6: the authors' code, C2, C3 (Abdul → Abbas → Hamoud, 60 s) → B4, D3
- **Abdul:** "Same laptop, same queries. The authors' BiDS is 1.8 to 2× faster than our BiDS, which is better engineering of the same algorithm. But C1 is 34 to 66× faster than their BiDS, because the algorithm does far less work."
- **Abbas:** "C2 is 72 to 154× faster than one-way BFS, but most of that is from searching both ends: a sequential bidirectional search already gets about 27×. C2's own gain is 2.2 to 3×. On roads it is 6.3× slower, because every level sweeps all vertices and roads need 711 levels."
- **Hamoud:** "C3 gave nothing. Its 20,000-edge cap was too small, so all 64 queries were deferred and restarted."

### Slide 7: limitations and conclusion (Hamoud → Abdul, 45 s) → C3, D2, D4
- **Hamoud:** "The limitations: threads add only 1.77× to C1, C2 needs a sparse frontier for roads, C3's cap should be 20 to 200× larger, and we had two laptops, not 96 cores."
- **Abdul:** "We also profiled with perf; that's Appendix A.6, and I'll show it live. At 8 threads BiDS spends 68% of its cycles relaxing edges and 23% waiting at OpenMP barriers. Its cache misses move 20.5 GB/s, and STREAM measures this laptop's bandwidth at 20 GB/s. So it sits on the Roofline memory roof. More cores can't help; scanning fewer edges can, and that's exactly what C1 does."

---

## 2. Live demo (about 4 minutes, Abdul drives, others explain)

### F1: build and run (20 s)
```bash
make && make test
```
Expect 7 `PASS` lines, including `PASS 184873 independently checked distances`.

### F2: baseline and parallel on the same input, with correctness (90 s)
Hand graph (Hamoud explains). Expect the same output from both:
```bash
./build/ppsp --graph data/hand.graph --queries data/hand.queries --algorithm bidijkstra --verify
./build/ppsp --graph data/hand.graph --queries data/hand.queries --algorithm balanced --threads 4 --verify
```
Both print `10, 12, INF, 0, 10, 10` and `verified`. Say: "0→5 is 10 along 0-2-1-3-4-5, which you can trace in `data/hand.graph`. Vertex 7 is disconnected, so the answer is INF. 3→3 is 0. 5→0 checks the reverse direction, and the last query repeats the first."

Real graph, RMAT-18 (178 K vertices, 4.2 M edges), 20 median-distance queries. Each command takes 6–15 s:
```bash
R=~/pdc-data/rmat18/weighted
./build/ppsp --graph $R/graph.txt --queries $R/p50.queries --algorithm bidijkstra --repeat 1 --warmup 0 --verify
./build/ppsp --graph $R/graph.txt --queries $R/p50.queries --algorithm bids     --threads 8 --delta 4096 --verify
./build/ppsp --graph $R/graph.txt --queries $R/p50.queries --algorithm balanced --threads 8 --delta 4096 --verify
```
Measured today:

| Method | Time |
|---|---|
| Sequential BiDijkstra | ~0.8–0.9 s |
| Paper BiDS, 8 threads | ~1.2–1.4 s |
| C1, 8 threads | ~0.25–0.4 s |

All three print `verified`. Say: "Same queries, same answers, checked against Dijkstra. The paper's BiDS is slower than the sequential search here because Δ-stepping re-relaxes edges. C1 is 2 to 3× faster than the sequential search on RMAT; on LiveJournal the gap is 108×."

**Always pass `--delta 4096` on weighted graphs.** The default Δ of 64 is very slow.

### F3: profiling and a performance finding (60 s)
```bash
perf stat -e cycles,instructions,cache-misses ./build/ppsp --graph $R/graph.txt --queries $R/p50.queries --algorithm bids --threads 8 --delta 4096 --repeat 1 --warmup 0 > /dev/null
perf record -q -F 1999 -o /tmp/p.data ./build/ppsp --graph $R/graph.txt --queries $R/p50.queries --algorithm bids --threads 8 --delta 4096 > /dev/null
perf report -i /tmp/p.data --stdio --sort dso,symbol | head -15
```
Measured today:
- `relax_tasks` takes about 56%; that is our edge-relaxation loop in `src/parallel.cpp`.
- `libgomp` takes about 35%; those are threads waiting at OpenMP barriers.
- IPC is under 1.

Then show **Appendix A.6** (`results/m1/perf/`) for LiveJournal: relaxation 68%, barriers 23%, IPC 0.37, traffic 20.5 GB/s against 20 GB/s STREAM, so it sits on the memory roof.

Say: "The hotspot is the relaxation loop, and it is memory-bound: low IPC, half of all cache references miss, and traffic equals the bandwidth. That's why threads give under 2× and why cutting edges, which is what C1 does, is the real win."

### Optional, if there is time: the LiveJournal headline (each command loads for about 40 s, so talk meanwhile)
```bash
L=~/pdc-data/lj/weighted
./build/ppsp --graph $L/graph.txt --queries $L/p50.queries --algorithm balanced --threads 8 --delta 4096 --repeat 1 --warmup 0
```
Expect about 0.2–0.3 s for C1. The sequential baseline takes about 22 s; it's in the report.

---

## 3. Viva by rubric item

| Item | Likely question | Short answer | Show |
|---|---|---|---|
| **A1** | Does the baseline work? | Sequential Dijkstra and BiDijkstra plus our OpenMP ET and BiDS; `make test` passes and every run is verified. | Demo F1 |
| **A2** | What exactly did you implement from the paper, and what did you leave out? | ET and BiDS with μ/2 pruning on Δ-stepping. A* was left out because there are no coordinates. Vertex-cover batching, ρ-stepping and distributed memory are out of scope. | Report §2, slide 3 |
| **A3** | Theory behind the baseline? | Dijkstra with a binary heap is O((n + m) log n), and perf shows the heap at 31%: that's the log n part. Δ-stepping trades extra relaxations for parallel rounds: our BiDS scans 3.3× more edges than BiDijkstra on LiveJournal. Bidirectional search covers two balls of radius μ/2 instead of one of radius μ. Roofline: 0.32 instructions per byte against a ridge of 1.7, so it's memory-bound. | Report §3, A.6 |
| **B1** | How is the work split? | Inside a query: a bucket's edges are cut into tasks of ≤1,024 edges with `schedule(dynamic)`, so hubs are shared. Across queries: one query per thread (inter) or all threads on one query (intra). Small frontiers run serially. | Slide 4 |
| **B2** | Is OpenMP used meaningfully? | Yes: a parallel relaxation per round, atomics, per-thread buffers, and SIMD in C2. BiDS scales 2.6× at 8 threads on the 4-core i7. C1 scales less because it has little work left. | Table 1 |
| **B3** | How do you avoid races? | Distances use CAS write-min and μ uses an atomic min. Each thread writes only its own buffer, merged after the barrier with prefix sums. C2 uses atomic OR. ThreadSanitizer with Archer is clean. | `src/parallel.cpp`, report §4 |
| **B4** | What is your own contribution? | C1, C2 and C3; C1 is the strong one: 34–66× faster than the authors' BiDS. | Slides 5–6 |
| **C1** | Explain the small graph. | 8 vertices: 0→5 = 10 via 0-2-1-3-4-5, 0→6 = 12, and 7 is disconnected (∞). | `data/hand.graph`, demo F2 |
| **C2** | Do the baseline and parallel versions agree? | Yes: every algorithm on 1–8 threads matches Floyd–Warshall in tests and Dijkstra in every timed run. The authors' BiDS, our BiDS and C1 give the same answers on LiveJournal. | Appendix B |
| **C3** | Edge cases and assumptions? | Tested: s = t, unreachable vertices, reverse and duplicate queries, an empty batch, Δ from 1 to ∞−1, hubs, SIMD tails. Assumptions: positive weights, an undirected graph, unit weights for C2. | Report §4, §6.7 |
| **D1** | How did you measure? | Two CPUs, GCC 13.3 with -O3 and -march=native, threads pinned, median of 5 after a warm-up, 20 queries per distance class. | Report §5 |
| **D2** | Profiling? | perf record and perf stat on the sequential baseline and BiDS. Hotspots: the search loop 68% and heap 31%; relax_tasks 68% and barriers 23%. | A.6, demo F3 |
| **D3** | Speedup, efficiency? | Speedup against BiDijkstra, self-relative speedup and efficiency (Table 1), and queries per second for batches. | Slide 5, Table 1 |
| **D4** | Why does it stop scaling? | Memory bandwidth: 20.5 GB/s measured against 20 GB/s STREAM (Roofline). For C1 also Amdahl's law: only 519 of 1,470 rounds are big enough to run in parallel, which caps it at 1.77×. | §6.6, A.6 |
| **E1–E3** | Report, README, references, AI? | A 6-page body plus appendices, all generated from `results/`. The README has build, run and reproduce steps. There are 9 references, and AI use is disclosed in the report, README and source headers. | ZIP |

---

## 4. What each person must be able to explain alone (F4)

**Abdul:**
- μ/2 pruning and why it's correct.
- C1's stop rule: r_s + r_t ≥ μ, because any shorter path would already have been seen by both sides.
- 108× = 61× algorithm × 1.77× threads.
- Why the authors' BiDS beats ours: 32-bit distances, local queues, work stealing.
- The perf and Roofline numbers.

**Abbas:**
- C2's bit layout: forward bits 0–31, backward bits 32–63.
- The meeting test `seen & (seen >> 32)`.
- Why only one side advances per level: advancing both would miss odd-length paths.
- The AVX2 commit, which handles 4 words at once.
- Why C2 is fast on RMAT and LiveJournal (about 10 levels) but slow on roads (711 levels, full sweeps).
- The honest 2.2–3× figure.

**Hamoud:**
- C3's inter phase, work cap, deferral and intra phase.
- Why every query was deferred: the cap was 20,000 edges, while a typical query scans 470 K–3.9 M.
- The fix: set the cap from sample queries.
- The tests: the hand graph, 80 random graphs, all 5-vertex graphs, 2–8 threads, sanitizers.
- How the CAS write-min avoids races.

**Everyone:**
- What Δ is, and the trade-off: small Δ means many small rounds, large Δ means wasted re-relaxations.
- Where things are in the code:
  - `src/sequential.cpp`: baselines
  - `src/parallel.cpp`: ET, BiDS, C1
  - `src/batch.cpp`: C2, C3
  - `tests/test_ppsp.cpp`: tests

---

## 5. If something breaks live
- **perf says "permission denied":** rerun the `sysctl` line, or show `results/m1/perf/report-bids-t8.txt`.
- **A run is slow:** check that `--delta 4096` was passed. Otherwise say "the measured runs are in `results/`, each with its verification flag" and open `results/m1/lj/E1-E2-p50.csv`.
- **Times differ from the slides:** live runs are single runs on a warm laptop. The report uses the median of 5 after a warm-up.
