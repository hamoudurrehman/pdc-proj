#!/usr/bin/env bash
# Main-machine (M1) experiment plan, most important first. Unattended:
#
#   setsid nohup scripts/run_main_machine.sh >> ~/pdc-data/m1-run.log 2>&1 < /dev/null &
#   tail -f ~/pdc-data/m1-run.log            # watch progress
#
# - Resumable: finished steps are skipped, so after an interruption run it again.
# - Each finished step is committed and pushed, so results reach the team as
#   they arrive (results/m1/... and results/orionet/...).
# - Blocks system sleep while running. machine.txt records whether the laptop
#   was on battery (throttled timings) so the report can state it.
# - Big graphs (LiveJournal, roadNet-CA, Orkut) sweep two Delta values, W/64
#   and W/8 (Orionet's default scale), to keep the plan to about a day; RMAT-18
#   keeps the full sweep so it matches the other two machines.
set -uo pipefail   # no -e: one failed step must not stop the others
cd "$(dirname "$0")/.."

if [[ -z ${PDC_INHIBITED:-} ]] && command -v systemd-inhibit >/dev/null; then
    export PDC_INHIBITED=1
    exec systemd-inhibit --what=sleep:idle --who="pdc-experiments" \
        --why="Parallel PPSP benchmarks" --mode=block "$0" "$@"
fi

DATA=${PDC_DATA:-$HOME/pdc-data}
MACHINE=${MACHINE:-m1}
BIG_DELTAS=4096,32768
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

experiments() {  # experiments DATASET EXPERIMENTS DELTAS
    local out="results/$MACHINE/$1"
    if grep -q '"complete": true' "$out/execution.json" 2>/dev/null; then
        log "Skip $out (complete)"; return
    fi
    fetch "$1" || { log "FAILED preparing $1"; return; }
    log "E-run $1 ($2, deltas $3) -> $out"
    if python3 scripts/run_experiments.py --binary build/ppsp-native --prepared "$DATA/$1/weighted" \
            --unit-prepared "$DATA/$1/unit" --output "$out" --threads "$THREADS" \
            --experiments "$2" --deltas "$3"; then
        python3 scripts/plot_results.py experiments "$out" || log "Plotting $out failed"
        publish "$out" "Add $MACHINE $2 results on $1"
    else
        log "FAILED E-run on $1 (see $out/command-*.log)"
    fi
}

orionet() {  # orionet DATASET WORKLOADS DELTAS
    local out="results/orionet/$1"
    fetch "$1" || { log "FAILED preparing $1"; return; }
    log "Orionet comparison $1 ($2) -> $out"
    if python3 scripts/run_orionet_comparison.py --dataset "$DATA/$1" --output "$out" \
            --workloads "$2" --deltas "$3"; then
        python3 scripts/plot_results.py orionet "$out" || log "Plotting $out failed"
        publish "$out" "Add $MACHINE Orionet like-for-like comparison on $1 ($2)"
    else
        log "FAILED Orionet comparison on $1"
    fi
}

log "Start: machine=$MACHINE threads=$THREADS data=$DATA"
mkdir -p "$DATA"
make && make native && make orionet && make test || { log "Build or tests failed; stopping"; exit 1; }

# 1. Fair comparison on the paper's own graph: headline single-query and batch numbers.
orionet lj p50,batch64 "$BIG_DELTAS"
# 2. Synthetic graph, full E1-E5 (E4 only here), matching the other machines.
experiments rmat18 E1,E2,E3,E4,E5 auto
# 3. The rest of the LiveJournal comparison.
orionet lj p01,p99,unit-batch64 "$BIG_DELTAS"
# 4. E1-E3 and E5 on LiveJournal (paper graph).
experiments lj E1,E2,E3,E5 "$BIG_DELTAS"
# 5. High-diameter road network: comparison and scaling.
orionet roadca p01,p50,p99,batch64,unit-batch64 "$BIG_DELTAS"
experiments roadca E1,E2,E3 "$BIG_DELTAS"
# 6. Largest graph (117M edges), comparison only.
orionet orkut p50,batch64 "$BIG_DELTAS"
# 7. Cross-machine E1 figure, once the teammates' results are in.
git pull -q --rebase --autostash
if [[ -d results/m2/rmat18 && -d results/m3/rmat18 ]]; then
    python3 scripts/plot_results.py machines "results/$MACHINE/rmat18" results/m2/rmat18 results/m3/rmat18 \
        --output results/plots && publish results/plots "Add cross-machine E1 figure"
fi
log "All steps finished"
