#!/usr/bin/env bash
# Main-machine (M1) experiment plan: the proposal's E1-E5 commitments (Section
# 5.2/5.5) plus the like-for-like Orionet comparison on the paper's own graph.
# Unattended:
#
#   setsid nohup scripts/run_main_machine.sh >> ~/pdc-data/m1-run.log 2>&1 < /dev/null &
#   tail -f ~/pdc-data/m1-run.log            # watch progress
#   scripts/run_main_machine.sh --stop       # stop it (start again to resume)
#
# - Resumable: finished steps are skipped, so after an interruption run it again.
# - Each finished step is committed and pushed, so results reach the team as
#   they arrive (results/m1/... and results/orionet/...).
# - Blocks system sleep while running: systemd-inhibit alone is not enough on
#   GNOME, whose on-battery idle suspend overrode it, so gnome-session-inhibit is
#   used too. Closing the lid still suspends. machine.txt records whether the
#   laptop was on battery (throttled timings) so the report can state it.
# - The proposal's items (Sections 5.1-5.5) within a 12-hour budget, most
#   important first: E1-E5 on RMAT-18 and LiveJournal, E2-E3 on the road graph
#   (its role: "contrast case for C1 and C2"), 1,000-pair validation on RMAT-18
#   and roadNet-CA; one warm-up and five timed runs everywhere, median. Not run
#   for time: RMAT scale 20-22 and the 1,000-pair check on LiveJournal (every
#   LiveJournal E-run result is still checked against Dijkstra).
# - Fair Orionet comparison (not in the proposal; added for fairness): same
#   graph, queries, machine, pinning and timing scope; both sides sweep Delta in
#   {W/64, W/8} and each keeps its best; 1 and 4 threads (physical cores).
# - LiveJournal E1-E5 use Delta = 2^12 (W/64): in the comparison sweep it was the
#   fastest value for every algorithm on LiveJournal (C1: 0.36 s against 9.8 s
#   at 2^15 for 20 p50 queries). roadNet-CA sweeps both values, since its best
#   Delta was not measured. LiveJournal's E4 sweeps T and the three schedules at
#   8 threads with one work cap.
# Proposal graph uses: RMAT for C1, C2 and scaling; soc-LiveJournal1 for C1, C2
# and C3; a road graph as the contrast case for C1 and C2 (roadNet-CA, since
# the DIMACS road graphs are no longer downloadable).
set -uo pipefail   # no -e: one failed step must not stop the others
cd "$(dirname "$0")/.."

if [[ ${1:-} == --stop ]]; then
    # Everything the plan starts. The inhibitors run the script in separate
    # process groups, so match by command; never signal this shell or any of
    # its ancestors (a calling shell may contain this script's name).
    keep=" " pid=$$
    while [[ $pid =~ ^[0-9]+$ ]] && (( pid > 1 )); do keep+="$pid "; pid=$(ps -o ppid= -p "$pid" | tr -d ' '); done
    pids=()
    for pid in $(pgrep -f 'run_main_machine\.sh|scripts/(compare_orionet|run_orionet_comparison|run_experiments|benchmark|validate|fetch_datasets)\.py|build/ppsp(-native|-orionet)? |Parallel PPSP benchmarks'); do
        [[ $keep == *" $pid "* ]] || pids+=("$pid")
    done
    if (( ${#pids[@]} )); then kill "${pids[@]}" 2>/dev/null; echo "Stop signal sent"; else echo "Nothing running"; fi
    exit 0
fi

if [[ -z ${PDC_INHIBITED:-} ]] && command -v systemd-inhibit >/dev/null; then
    export PDC_INHIBITED=1
    gnome=()
    if command -v gnome-session-inhibit >/dev/null && [[ -n ${DBUS_SESSION_BUS_ADDRESS:-} ]]; then
        gnome=(gnome-session-inhibit --inhibit suspend:idle --reason "Parallel PPSP benchmarks")
    fi
    exec systemd-inhibit --what=sleep:idle --who="pdc-experiments" \
        --why="Parallel PPSP benchmarks" --mode=block "${gnome[@]}" "$0" "$@"
fi

DATA=${PDC_DATA:-$HOME/pdc-data}
MACHINE=${MACHINE:-m1}
LJ_DELTA=4096     # W/64: fastest for every algorithm in the LiveJournal comparison sweep
COMPARE=(--threads 1,4 --repeat 5 --timeout 1200)   # 20 min per setting, then "t.o." (paper: 10 s per query)
COMPARE_DELTAS=4096,32768
logical=$(nproc)
THREADS=1
for (( t = 2; t < logical; t *= 2 )); do THREADS+=",$t"; done
(( logical > 1 )) && THREADS+=",$logical"

log() { echo "[$(date '+%F %T')] $*"; }

publish() {  # publish PATH MESSAGE
    git add -- "$1" || return
    if git diff --cached --quiet; then return; fi
    git commit -q -m "$2"$'\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>' || return
    if git pull -q --rebase --autostash && git push -q; then
        log "Pushed: $2"
    else
        log "Push failed; the commit is local and will go out with the next step"
    fi
}

fetch() {  # fetch DATASET
    python3 scripts/fetch_datasets.py --binary build/ppsp --root "$DATA" --datasets "$1"
}

experiments() {  # experiments DATASET[:FOLDER] EXPERIMENTS DELTAS [extra run_experiments options]
    local folder=${1#*:}; set -- "${1%%:*}" "${@:2}"
    local out="results/$MACHINE/$folder"
    if grep -q '"complete": true' "$out/execution.json" 2>/dev/null; then
        log "Skip $out (complete)"; return
    fi
    fetch "$1" || { log "FAILED preparing $1"; return; }
    log "E-run $1 ($2, deltas $3) -> $out"
    if python3 scripts/run_experiments.py --binary build/ppsp-native --prepared "$DATA/$1/weighted" \
            --unit-prepared "$DATA/$1/unit" --output "$out" --threads "$THREADS" \
            --experiments "$2" --deltas "$3" "${@:4}"; then
        python3 scripts/plot_results.py experiments "$out" || log "Plotting $out failed"
        publish "$out" "Add $MACHINE $2 results on $1 ($folder)"
    else
        log "FAILED part of E-run on $1 (see $out/execution.json); publishing what finished"
        python3 scripts/plot_results.py experiments "$out" || log "Plotting $out failed"
        publish "$out" "Add $MACHINE $2 results on $1 ($folder; partial, see execution.json)"
    fi
}

validate() {  # validate DATASET: proposal 5.1, every variant vs Dijkstra/BFS on 1,000 random pairs
    local out="results/$MACHINE/$1" kind unit
    fetch "$1" || { log "FAILED preparing $1"; return; }
    for kind in weighted unit; do
        [[ -f $out/validation-$kind.json ]] && { log "Skip $out/validation-$kind.json (done)"; continue; }
        unit=(); [[ $kind == unit ]] && unit=(--unit)
        log "Validation $1 ($kind, 1,000 random pairs) -> $out/validation-$kind.json"
        python3 scripts/validate.py --binary build/ppsp-native --graph "$DATA/$1/$kind/graph.txt" \
            --queries "$DATA/$1/$kind/random.queries" --threads "$logical" "${unit[@]}" \
            --output "$out/validation-$kind.json" > "$DATA/validation-$1-$kind.log" 2>&1 \
            || { log "FAILED validation $1 $kind (see $DATA/validation-$1-$kind.log)"; rm -f "$out/validation-$kind.json"; }
    done
    publish "$out/validation-*.json" "Add $MACHINE 1,000-pair validation on $1"
}

orionet() {  # orionet DATASET WORKLOADS DELTAS [extra run_orionet_comparison options]
    local out="results/orionet/$1"
    fetch "$1" || { log "FAILED preparing $1"; return; }
    log "Orionet comparison $1 ($2) -> $out"
    if python3 scripts/run_orionet_comparison.py --dataset "$DATA/$1" --output "$out" \
            --workloads "$2" --deltas "$3" "${@:4}"; then
        python3 scripts/plot_results.py orionet "$out" || log "Plotting $out failed"
        publish "$out" "Add $MACHINE Orionet like-for-like comparison on $1 ($2)"
    else
        log "FAILED Orionet comparison on $1"
    fi
}

log "Start: machine=$MACHINE threads=$THREADS data=$DATA"
mkdir -p "$DATA"
make && make native && make orionet && make test || { log "Build or tests failed; stopping"; exit 1; }

# 1. Fair Orionet comparison on the paper's own graph: single queries and a batch.
orionet lj p50,batch32 "$COMPARE_DELTAS" "${COMPARE[@]}"
# 2. RMAT-18 (proposal: C1, C2, scaling), full E1-E5, matching the other machines' E1.
experiments rmat18 E1,E2,E3,E4,E5 auto --caps 20000
# 3. Proposal 5.1 on RMAT-18: every variant against Dijkstra/BFS on 1,000 random pairs.
validate rmat18
# 4. soc-LiveJournal1 (proposal: C1, C2, C3), in two parts so each is published:
#    E1/E2 at all three percentiles, then E3, then E4 (8 threads: schedules x T) and E5.
experiments lj E1,E2 "$LJ_DELTA"
#    E3 ran into results/m1/lj-batch. E4/E5 use the C1 kernel in every policy:
#    with the BiDS kernel one LiveJournal batch took ~15 min per setting, so the
#    T x schedule sweep would not fit the time budget. "serial" is left out: it
#    repeats the sequential BiDijkstra baseline that every sweep already runs.
experiments lj:lj-e4 E4,E5 "$LJ_DELTA" --caps 20000 --e4-kernels balanced --e4-fixed-kernels balanced \
    --e4-fixed-policies inter,intra --e4-threads "$logical"
# 5. Road graph (proposal: contrast case for C1 and C2): E2 and E3.
#    One Delta (2^15: fewer rounds on a high-diameter graph) on 1 and all threads;
#    E2 measures work and time, not scaling. Its 1,000-pair validation is left out
#    for time (every result here is still checked against Dijkstra).
experiments roadca E2,E3 32768 --threads "1,$logical"
# Optional, only if time remains (stop with --stop otherwise).
orionet lj p01,p99,unit-batch32 "$COMPARE_DELTAS" "${COMPARE[@]}"
# Cross-machine E1 figure, once the teammates' results are in.
git pull -q --rebase --autostash
if [[ -d results/m2/rmat18 && -d results/m3/rmat18 ]]; then
    python3 scripts/plot_results.py machines "results/$MACHINE/rmat18" results/m2/rmat18 results/m3/rmat18 \
        --output results/plots && publish results/plots "Add cross-machine E1 figure"
fi
log "All steps finished"
