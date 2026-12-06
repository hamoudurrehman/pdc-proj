# Parallel Point-to-Point Shortest Paths in OpenMP

CS-3006 Parallel and Distributed Computing, Fall 2026 · Group PDC X34, Section D
Abdul Hadi (23i-0676), Abbas Raza (23i-0512), Hamoud Ur Rehman (23i-0607)

**Base paper (catalogue no. 34).** Xiaojun Dong, Andy Li, Yan Gu, Yihan Sun. *Parallel Point-to-Point Shortest Paths and Batch Queries.* ACM SPAA 2025. arXiv:2506.16488.

We reimplement the paper's parallel early termination (ET) and bidirectional search (BiDS, μ/2 pruning) on Δ-stepping in C++17/OpenMP. We then add three contributions:

- **C1 `balanced`.** Balanced bidirectional stepping. Each direction keeps its own buckets, the search always expands the side with less edge volume, and it stops on an exact radius-sum rule.
- **C2 `bitbfs`.** Bit-parallel bidirectional batch BFS. It packs 32 queries into each 64-bit word per vertex and uses a scalar or AVX2 commit.
- **C3 `adaptive`.** Two-level batch scheduling. It first runs whole queries in parallel under a work cap, then reruns the queries that hit the cap with all threads.

The report is [`docs/report/report.pdf`](docs/report/report.pdf). An interactive version is in [`docs/report/report.html`](docs/report/report.html); open it in a browser. The slides are [`docs/presentation/presentation.pdf`](docs/presentation/presentation.pdf). Every figure, table and number in both is generated from `results/`.

## Repository layout

| Path | Contents |
|---|---|
| `src/` | All of our code. The algorithm files are in the table below. Two support files: `graph.cpp` (CSR loader) and `main.cpp` (command-line interface). |
| `tests/` | Floyd–Warshall-checked unit tests (`test_ppsp.cpp`), CLI and workflow tests, ThreadSanitizer smoke test |
| `data/` | Hand-checked test graph `hand.graph`, its queries and expected all-pairs distances |
| `scripts/` | Dataset download and preparation, experiment runner (E1–E5), Orionet comparison, plots, report builder |
| `adapters/` | Thin adapter that calls the authors' unmodified Orionet kernels (comparison only) |
| `results/` | Raw measurements (JSON/CSV/logs), one folder per machine and graph; `results/orionet/lj` is the comparison with the authors' code |
| `docs/` | Report, slides, proposal, course guidelines |

`src/` by algorithm:

| File | Algorithms |
|---|---|
| `sequential.cpp` | Sequential Dijkstra, bidirectional Dijkstra and BFS (baselines and correctness oracles) |
| `parallel.cpp` | Paper baseline: ET and BiDS. C1 is `balanced_buckets`. |
| `batch.cpp` | C2 and MS-BFS, plus the inter, intra and adaptive (C3) batch policies |
| `prepare.cpp` | Builds the largest connected component, adds weights and generates the query sets |

`results/direct-orionet/` is an early pilot that is **not** a fair comparison; see its `NOTE.md`. `results/milestone2/` holds the Milestone 2 acceptance and sanitizer checks.

## Dependencies

- Linux x86-64. Ubuntu 24.04 and Ubuntu on WSL 2 were tested.
- GCC with OpenMP, version 11 or newer. GCC 13.3.0 was tested.
- GNU make.
- Python 3.8 or newer. The scripts use only the standard library.
- Optional:
  - `matplotlib`, for the `results/*/plots` PNGs.
  - AVX2, which is detected at run time; there is a scalar fallback.
  - Clang 18 with LLVM libomp and Archer, for `make tsan`.
  - Chrome or Chromium, to print the report PDF.
  - Network access, to download the SNAP graphs and the Orionet source for the comparison.

```bash
sudo apt install -y build-essential python3 python3-matplotlib
```

## Build and test

```bash
make            # build/ppsp       (-O3 -DNDEBUG -std=c++17 -fopenmp)
make native     # build/ppsp-native (adds -march=native; used for all timings)
make test       # unit tests vs Floyd–Warshall, CLI and workflow tests
make sanitize   # AddressSanitizer + UndefinedBehaviorSanitizer
make tsan       # ThreadSanitizer (needs clang + libomp + Archer)
```

`make test` prints `PASS 184873 independently checked distances` from the unit tests, then PASS lines from the CLI and workflow tests.

## Running

One query, or a batch from a file:

```bash
./build/ppsp --graph data/hand.graph --source 0 --target 5 --algorithm bids --threads 4 --verify
./build/ppsp --graph data/hand.graph --queries data/hand.queries --algorithm balanced --threads 4 --verify
./build/ppsp --graph data/hand.graph --queries data/hand.queries --algorithm bitbfs --unit --verify
```

Expected output of the second command, as CSV on stdout followed by a summary line:

```
source,target,distance
0,5,10
0,6,12
0,7,INF
3,3,0
5,0,10
0,5,10
balanced: median 1.0e-05 s for 6 queries; 5 runs; verified
```

Algorithms (`--algorithm`):

| Name | What it is |
|---|---|
| `dijkstra`, `bidijkstra`, `bfs` | Sequential references |
| `et`, `bids` | Paper baseline: early termination and BiDS with μ/2 pruning on Δ-stepping |
| `balanced` | **C1** |
| `msbfs`, `bitbfs` | Bit-parallel one-way BFS (64 queries per word) and **C2** (32 bidirectional queries per word); need `--unit` |
| `serial`, `inter`, `intra`, `adaptive` | Batch policies. `adaptive` is **C3**. `--batch-kernel balanced` uses C1 inside them. |
| `orionet-bids`, `orionet-multi` | The authors' code, after `make orionet` |

Main options:

| Option | Meaning |
|---|---|
| `--threads N` | Number of OpenMP threads |
| `--delta N` | Stepping width Δ (default 64; our experiments use 4096 or 32768) |
| `--threshold N` | Minimum frontier edges before a round runs in parallel (default 2048) |
| `--work-cap N` | C3 edge budget per query (default 20000) |
| `--schedule static\|dynamic\|guided` | How the batch policies hand queries to threads |
| `--repeat N`, `--warmup N` | Timed and untimed runs; the median is reported |
| `--verify` | Check every distance against Dijkstra (or BFS for unit weights) |
| `--json` | Full JSON with raw times and work counters |
| `--profile FILE` | Per-round CSV used for E5 |

`./build/ppsp --help` lists everything.

### Input format

- **Graph:** a first line `N M`, then M lines `u v weight` with zero-based vertex IDs and positive integer weights. Lines starting with `#` are comments. Two other formats are accepted:
  - `--format dimacs`: `p sp N M` / `a u v w`, one-based.
  - `--format snap`: unweighted `u v` pairs.
- Every input is treated as **undirected** and stored as CSR with two arcs per edge. Duplicate edges keep their minimum weight.
- **Queries:** one `source target` pair per line, zero-based, with no header.
- **Output:** one distance per query, in input order. `INF` means unreachable (`null` in JSON).

## Reproducing the experiments

Graphs are downloaded to `~/pdc-data`, outside the repository, and prepared there:

```bash
python3 scripts/fetch_datasets.py --datasets rmat18,lj,roadca --root ~/pdc-data
```

This produces the largest connected component, weights drawn uniformly from [1, 2^18], unit-weight copies and the query sets: p01, p50 and p99 distance percentiles, and batches of 32, 64 and 256.

**E1–E5 on one machine.** This builds, tests, prepares the data, runs the experiments and draws the plots:

```bash
scripts/run_machine.sh <label> rmat18 E1,E2,E3,E4,E5
```

The same, with full control over the settings:

```bash
python3 scripts/run_experiments.py --binary build/ppsp-native \
    --prepared ~/pdc-data/lj/weighted --unit-prepared ~/pdc-data/lj/unit \
    --output results/<label>/lj --threads 1,2,4,8 --deltas 4096 --experiments E1,E2
```

**Comparison with the authors' code.** It uses the same graph, queries, machine, CPU pinning, Δ sweep and checks for both programs:

```bash
python3 scripts/fetch_orionet.py && make orionet
python3 scripts/run_orionet_comparison.py --dataset ~/pdc-data/lj --output results/orionet/lj \
    --workloads p50,batch32 --threads 1,4 --deltas 4096,32768 --timeout 1200
```

**Report and slides.** These rebuild `docs/report/report.html` and `report.pdf`, and `docs/presentation/presentation.html` and `presentation.pdf`, from `results/`:

```bash
python3 scripts/build_report.py
python3 scripts/build_slides.py
```

Timing covers search, per-query resets and scheduling. It excludes graph loading, workspace allocation, verification and output. Each reported number is the median of 5 timed runs after 1 warm-up. The OpenMP environment is `OMP_DYNAMIC=FALSE OMP_PROC_BIND=spread OMP_PLACES=cores`.

## Main results (from the report)

- **LiveJournal, median-distance queries, 8 threads.** C1 is 108× faster than sequential bidirectional Dijkstra and 79× faster than our BiDS.
  - Most of this gain comes from scanning 55× fewer edges. Threads add 1.8×.
  - On roadNet-CA, C1 gains only 1.6×.
- **The authors' code.** Their BiDS is 1.8–2.1× faster than our BiDS reimplementation, and 34–66× slower than C1.
- **C2.** It is 72–154× faster than sequential BFS on RMAT-18 and LiveJournal, but slower on the road network, where each of its roughly 700 levels sweeps every vertex.
- **C3.** It did not help: its 20,000-edge cap deferred every query.

## Attribution and AI disclosure

- **Orionet** (github.com/ucrparlay/Orionet, commit c4acb32) and **ParlayLib** belong to their authors. They are not part of this repository. `scripts/fetch_orionet.py` downloads the pinned commit into `external/` for the comparison, and only `adapters/` is ours.
- **Datasets:** soc-LiveJournal1 and roadNet-CA come from SNAP (snap.stanford.edu/data). RMAT graphs are generated by `scripts/generate_graph.py`.
- **AI assistance:**
  - The code and implementation were designed and drafted by the team. OpenAI Codex and Claude Code assisted in the coding, including the adapter.
  - Claude Code also helped with later fixes, the experiment scripts and the report.
  - The proposal was drafted with Claude.

  Details are in the report and the source headers. The group checked the code, ran the measurements, and is responsible for all code and claims.
