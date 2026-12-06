# Team guide: remaining work (Paper 34, Parallel PPSP)

> **Status, 7 Dec 2026: only the demo is left. No more runs are needed.**
> - **Report:** done. It is generated from `results/` by `scripts/build_report.py` into `docs/report/report.pdf` (6-page body) and `report.html` (interactive). Do not hand-edit these files; send corrections to Abdul.
> - **README.md:** done.
> - **Slides:** done, 7 slides in `docs/presentation/presentation.pdf`, generated from `results/` by `scripts/build_slides.py`. Do not hand-edit; send corrections to Abdul. Everyone should read them before the demo.
> - **Abdul:** demo recording and the submission ZIP.
>
> The sections below are the original plan, kept for reference.

The code is finished and tested. What remains is **experiment runs on each laptop, the README, the report and the slides**. This file says who does what, the exact commands, and the rules.

| Who | Machine | Runs | Writing |
|---|---|---|---|
| Abbas Raza | M2 (i5-8350U) | `scripts/run_machine.sh m2` | README.md; report §1–3, §5, C2 and the Orionet comparison; **all slides** |
| Hamoud Ur Rehman | M3 (i5-13450HX, WSL 2) | `scripts/run_machine.sh m3` | Report §4, §6, §7 (E1, E2, E4, E5), §8, C1 and C3 |
| Abdul Hadi | M1 (i7-8650U, 31 GB) | E1–E5 on RMAT-18 and LiveJournal, E1–E3 on roadNet-CA, plus the Orionet comparison on LiveJournal | Reviews everything; fixes any code problem |

## Rules

1. **Do not change code.** That means anything in `src/`, `adapters/`, `scripts/`, `tests/`, `data/` and the `Makefile`. If a command fails, do not try to fix it. Copy the **full** terminal output and send it to Abdul, who will fix it and push. Change code only if Abdul agrees that it's needed.
2. **Commit only your own files:** `results/<your machine>/`, `README.md` (Abbas), and the report and slide files under `docs/`.
3. **Never commit graphs.** They live in `~/pdc-data`, outside the repository, and they are hundreds of MB.
4. **Commit as yourself** so the history shows your work (step 0 below).
5. **Pull before you start and before you push:** `git pull --rebase`.

## 0. One-time setup

```bash
# Ubuntu or WSL 2 (Ubuntu). GCC 11 or newer is fine.
sudo apt update && sudo apt install -y build-essential git python3 python3-matplotlib

# WSL users: clone inside the Linux home folder (~), NOT under /mnt/c.
# /mnt/c is far slower and would distort every timing.
cd ~
git clone https://github.com/hamoudurrehman/pdc-proj.git
cd pdc-proj
git config user.name  "Your Name"
git config user.email "the-email-on-your-GitHub-account"
```

Hamoud owns the GitHub repository and must add Abbas and Abdul as collaborators (Settings → Collaborators).

## 1. Runs (start these first; they take hours)

Before running:
- Plug in the charger and set the power mode to **Best performance**.
- **Turn off automatic sleep** — Abdul's laptop suspended overnight and lost 6 hours:
  - Ubuntu: Settings → Power → **Automatic Suspend: Off** (both "On Battery" and "Plugged In").
  - Windows (WSL): Settings → System → Power & battery → Screen and sleep → **Never** for "put my device to sleep".
  - Don't close the lid.
- Close the browser and other programs. Don't use the laptop while it runs: anything else running makes the timings wrong.
- On WSL 2, Linux sees only half of the Windows RAM by default. Hamoud: create `C:\Users\<you>\.wslconfig` with these two lines, then run `wsl --shutdown` in PowerShell and reopen Ubuntu.
  ```
  [wsl2]
  memory=10GB
  ```

Then run one command:

```bash
git pull --rebase
scripts/run_machine.sh m2      # Abbas
scripts/run_machine.sh m3      # Hamoud
```

The script runs these steps:
1. Builds the code and runs the test suite. If any test fails, stop and send Abdul the output.
2. Generates the RMAT scale-18 graph (262,144 vertices, about 4 million edges) in `~/pdc-data`.
3. Runs E1, E2, E3 and E5 with 1, 2, 4, … threads up to your CPU's thread count. E4 (the slow scheduling sweep) runs on Abdul's machine only, because the proposal repeats only E1 on all three machines.
4. Writes the plots.

Expected time: **about 2–3 hours** (measured: one RMAT-18 query set takes 3–17 s per run, and every configuration runs 6 times). Leave it running, e.g. overnight. If it stops halfway, just run the same command again.

When it prints `DONE`:
```bash
cat results/m2/rmat18/execution.json | grep complete     # must say "complete": true
git add results/m2
git commit -m "Add M2 (i5-8350U) E1-E5 results on RMAT scale 18"
git pull --rebase && git push
```
(Use `m3` instead of `m2` for Hamoud.)

**Optional (Hamoud, only after RMAT finishes):** `scripts/run_machine.sh m3 lj` adds soc-LiveJournal1, the same graph the paper used. It downloads 260 MB and needs about 8 GB of RAM in WSL. If it runs out of memory, skip it and say so in the report.

Every `results/<machine>/<dataset>/` folder contains:
- `machine.txt`: CPU, RAM, OS and compiler, for the setup table in report §6.
- `E1-E2-p01/p50/p99.json/.csv`, `E3-batch*.json/.csv`, `E5-*.csv`: raw timings for every run (plus `E4-*` on Abdul's machine).
- `plots/*.png`: the figures, plus a CSV next to each one with the numbers behind it.

### Abdul's runs (for reference; the report uses them)

`scripts/run_main_machine.sh` runs the proposal's items on M1 unattended within a 12-hour budget (one warm-up and five timed runs everywhere, as proposal §5.3 says), most important first, and pushes each result as it finishes:
1. **Fair Orionet comparison** on LiveJournal (p50 queries and a 32-query batch): same graph, queries, machine and timing; both sides sweep Δ ∈ {2^12, 2^15} and keep their best; 1 and 4 threads → `results/orionet/lj/`
2. RMAT-18 E1–E5 → `results/m1/rmat18/`
3. **Proposal §5.1 validation** on RMAT-18: every variant checked against Dijkstra (BFS for C2) on 1,000 random pairs → `results/m1/rmat18/validation-*.json`
4. LiveJournal E1+E2 at all three percentiles → `results/m1/lj/`; then E3, E4 (8 threads, the three schedules × T) and E5 → `results/m1/lj-batch/`
5. roadNet-CA E2+E3 (the road "contrast case for C1 and C2") and its 1,000-pair validation → `results/m1/roadca/`
6. If time remains: the rest of the Orionet comparison (p01, p99, unit weights)
7. The cross-machine E1 figure, once `results/m2` and `results/m3` exist → `results/plots/`

## 2. README.md (Abbas)

The course guide (§9 of `docs/project-guidelines.txt`) requires these README sections: **dependencies, compiler/version, compile command, exact run commands, input format, expected output, reproduction steps.** Everything you need is below or in `./build/ppsp --help` and `./build/ppsp prepare --help`.

- **Dependencies:** Linux, g++ 11+ with OpenMP, Python 3 (standard library), and matplotlib for the plots only. Optional: git, for the pinned Orionet reference (`python3 scripts/fetch_orionet.py`).
- **Build:** `make` → `build/ppsp`; `make native` → `build/ppsp-native` (`-march=native`); `make test`; `make orionet` and `make test-orionet` (the original authors' kernels, for the comparison only).
- **Hand-checkable example:** `data/hand.graph` has 8 vertices; vertex 7 is disconnected. All pairwise distances are in `data/hand.expected.csv`.
  ```
  $ ./build/ppsp --graph data/hand.graph --queries data/hand.queries --algorithm bids --threads 4 --verify
  source,target,distance
  0,5,10
  0,6,12
  0,7,INF
  3,3,0
  5,0,10
  0,5,10
  ```
  The path for 0→5 is 0-2-1-3-4-5 = 1+2+1+3+3 = 10. The algorithm names are in `--help`: `bids` is the paper's method, `balanced` is C1, `bitbfs` is C2 (needs `--unit`), and `adaptive` is C3.
- **Input formats:** copy the "Graph:/DIMACS:/Queries" lines from `./build/ppsp --help`.
- **Reproduction:** `scripts/fetch_datasets.py`, `scripts/run_machine.sh`, `scripts/run_experiments.py`, `scripts/run_orionet_comparison.py` and `scripts/plot_results.py`. Each one explains itself with `--help`.
- **Layout:** describe `src/`, `adapters/`, `scripts/`, `tests/`, `data/`, `results/` and `docs/` in one line each (see the code map below).
- **Attribution:** Orionet (github.com/ucrparlay/Orionet, pinned commit in `external/ORIONET_SOURCE.txt`) and ParlayLib (MIT). Orionet is downloaded separately and is not our code.

## 3. Report (5–6 pages, structure from §9.1 of the course guide)

Use `docs/proposal/Milestone2-Proposal-Paper34.pdf` as the starting point. Most of §1–5 can be adapted from it. Update anything that changed (listed in "What changed since the proposal" below).

| § | Section | Owner | Sources |
|---|---|---|---|
| 1 | Title, members, sections, base-paper citation | Abbas | proposal page 1 |
| 2 | Problem and paper summary | Abbas | proposal §1 |
| 3 | Core technique and scope: what we built and what we left out | Abbas | proposal §2, plus "What changed" below |
| 4 | Baseline and parallel design: pseudocode, data structures, decomposition, synchronisation; C1 and C3 | Hamoud | proposal §3–4.2; `src/parallel.cpp`, `src/batch.cpp` |
| 4 | C2 design (bit layout, meeting test, AVX2 pass) | Abbas | proposal §3 C2; `src/batch.cpp` |
| 5 | Correctness validation: hand graph, oracle checks, stress tests, sanitizers | Abbas | `make test` output; `results/milestone2/acceptance.json` and `sanitizers.json`; the 1,000-pair checks per graph in `results/m1/*/validation-*.json` |
| 6 | Experimental setup: CPU, RAM, OS, compiler, flags, graph sizes, thread counts | Hamoud | each `results/*/*/machine.txt`; graph sizes in each `manifest.json` |
| 7 | Results and discussion: E1, E2, E4, E5 | Hamoud | `results/*/*/plots/` |
| 7 | Results: E3 (C2) | Abbas | `results/*/*/plots/E3-*` |
| 7 | Comparison with the original Orionet code: setup, like-for-like results, what differs from the paper | Abbas | `results/orionet/*/plots/`, `results/direct-orionet/NOTE.md`, "Rules for results" below |
| 8 | Conclusion, references, AI disclosure, member contributions | Hamoud | proposal §6 |

Write in Google Docs or Word, export to `report.pdf` and commit it to `docs/report/`.

## 4. Slides (5–7, the course guide asks for: paper, scope, algorithm, implementation, correctness, results, limitations)

| # | Slide | Owner |
|---|---|---|
| 1 | Paper and problem (PPSP, why parallel BiDS is hard) | Abbas |
| 2 | Our scope: baseline + C1, C2, C3; what we excluded | Abbas |
| 3 | Algorithm: the μ/2 pruning rule and C1's radius-sum rule | Abbas |
| 4 | Implementation: OpenMP design, C2 bit-parallel, C3 adaptive | Abbas |
| 5 | Correctness evidence | Abbas |
| 6 | Results: thread scaling on 3 machines, C1 work saved, Orionet like-for-like | Abbas |
| 7 | Limitations and honest negatives | Abbas |

Abbas builds the whole deck. Hamoud's report sections (§4 design, §7 results) are the source for slides 3, 4 and 6, so Hamoud sends Abbas the figures and key numbers as soon as they are ready. Start from `docs/proposal/Milestone2-Proposal-Paper34-slides.pptx`, export to `presentation.pdf` and commit both to `docs/slides/`.

## 5. Rules for results (marks depend on these)

The course guide (§10 and §12) says: only our own measurements, no copied numbers, no fabrication, and marks for *explaining* modest or negative speedups.

- **Use only numbers from `results/`.** Never put the paper's timings in our tables. You may *quote* the paper's claims in §2 if you cite them.
- **Orionet comparison:** use only the like-for-like figure and CSV in `results/orionet/<graph>/plots/`. These compare the same algorithm on the same graph, queries and machine. Do **not** use the "12–28× faster" figures in `results/direct-orionet/`. That was an early pilot on tiny synthetic graphs (8,192 vertices, weights ≤ 100, uniform random queries), and it compared our C3 batch mode against Orionet's one-at-a-time mode. On a graph that small, Orionet's per-round overhead dominates. If you mention it at all, call it a pilot and say why it is not a fair comparison.
- **State what differs from the paper:** 4–16 threads instead of 96 cores; graphs up to ~43M edges (LiveJournal) instead of billions; roadNet-CA (SNAP) instead of their OpenStreetMap roads, because the DIMACS site is offline; the median of 5 runs instead of their mean of 5 and geometric mean.
- **Report negative results and explain them with E5.** For example, the pilot showed C2 slower than one-way MS-BFS and Orionet's BiDS faster than ours at 8 hyper-threads.
- **Efficiency:** E = S / P. Note that thread counts above the physical core count use hyper-threads.
- **AI disclosure (§8):** the proposal was drafted with Claude; the code was written with OpenAI Codex assistance (see the source headers); the experiment scripts and fixes were made with Claude Code. Every member remains responsible for all of it.
- **Member contributions (§8):** list accurately what each person did.
- **Viva:** any of us can be asked about any part. Read the proposal, then `src/parallel.cpp` (paper baseline + C1) and `src/batch.cpp` (C2 + C3). Ask Abdul to walk you through them.

## What changed since the proposal (put these in report §3)

- The original Orionet code is now also **run** as a comparison baseline, through adapters in `adapters/`, unmodified and with attribution. The proposal said it would be a reading reference only.
- The DIMACS road graph is replaced by **roadNet-CA** (SNAP); RMAT uses **scale 18** on all three laptops (so E1 is comparable across machines). Scale 20–22 from the proposal was not run: there was not enough time (and M3's 12 GB is too small).
- Time limits (state these honestly): the 1,000-pair validation ran on RMAT-18 and roadNet-CA, not LiveJournal; on LiveJournal every distance in every E1–E5 run was still checked against Dijkstra. LiveJournal's E4 ran at 8 threads only. The road graph ran E2 and E3 (its stated role), not E1.
- The machines are M1 = i7-8650U (4 cores / 8 threads, 31 GB), M2 = i5-8350U, M3 = i5-13450HX. M1 differs from the proposal's table.

## Code map (for reading; do not edit)

| Path | What it is |
|---|---|
| `src/graph.cpp` | Loaders (edge list, DIMACS, SNAP), symmetrisation, CSR, largest component |
| `src/sequential.cpp` | Dijkstra, bidirectional Dijkstra, BFS: the correctness oracle and T_serial |
| `src/parallel.cpp` | Paper baseline: OpenMP Δ-stepping with ET and BiDS (μ/2 rule); C1 balanced search |
| `src/batch.cpp` | C2 bit-parallel bidirectional BFS (AVX2); C3 adaptive two-level batches; batch policies |
| `src/prepare.cpp` | Dataset preparation: largest component, percentile queries, batches |
| `src/main.cpp` | Command-line tool (`./build/ppsp --help`) |
| `adapters/` | Calls the original Orionet kernels on our CSR (comparison only) |
| `scripts/` | Datasets, experiments, plots, Orionet comparison |
| `tests/` | Unit, stress, CLI, workflow and Orionet tests (`make test`, `make test-orionet`) |
| `results/milestone2/` | Correctness acceptance and sanitizer evidence |
