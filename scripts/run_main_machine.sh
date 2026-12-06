#!/usr/bin/env bash
# Main-machine (M1) experiment plan: the proposal's E1-E5 commitments (Section
# 5.2/5.5) plus the like-for-like Orionet comparison on the paper's own graph.
# Unattended:
#
#   setsid nohup scripts/run_main_machine.sh >> ~/pdc-data/m1-run.log 2>&1 < /dev/null &
#   tail -f ~/pdc-data/m1-run.log            # watch progress
#
# - Resumable: finished steps are skipped, so after an interruption run it again.
# - Each finished step is committed and pushed, so results reach the team as
#   they arrive (results/m1/... and results/orionet/...).
# - Blocks system sleep while running: systemd-inhibit alone is not enough on
#   GNOME, whose on-battery idle suspend overrode it, so gnome-session-inhibit is
#   used too. Closing the lid still suspends. machine.txt records whether the
#   laptop was on battery (throttled timings) so the report can state it.
# - Sized from measured LiveJournal timings (one Orionet BiDS setting on 20
#   queries: 116 s per run): RMAT-18 sweeps Delta in {W/64, W/8} like the other
#   machines; LiveJournal and roadNet-CA use W/8 (Orionet's default), the
#   Orionet comparison uses 1 and 4 threads (physical cores) and 3 timed runs,
#   and LiveJournal's E4 uses one threshold, one cap and the BiDS kernel.
# Proposal graph uses: RMAT for C1, C2 and scaling; soc-LiveJournal1 for C1, C2
# and C3; a road graph as the contrast case for C1 and C2 (roadNet-CA, since
# the DIMACS road graphs are no longer downloadable).
set -uo pipefail   # no -e: one failed step must not stop the others
cd "$(dirname "$0")/.."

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
BIG_DELTA=32768   # W/8 for weights in [1, 2^18]; Orionet's default
COMPARE=(--threads 1,4 --repeat 3)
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

experiments() {  # experiments DATASET EXPERIMENTS DELTAS [extra run_experiments options]
    local out="results/$MACHINE/$1"
    if grep -q '"complete": true' "$out/execution.json" 2>/dev/null; then
        log "Skip $out (complete)"; return
    fi
    fetch "$1" || { log "FAILED preparing $1"; return; }
    log "E-run $1 ($2, deltas $3) -> $out"
    if python3 scripts/run_experiments.py --binary build/ppsp-native --prepared "$DATA/$1/weighted" \
            --unit-prepared "$DATA/$1/unit" --output "$out" --threads "$THREADS" \
            --experiments "$2" --deltas "$3" "${@:4}"; then
        python3 scripts/plot_results.py experiments "$out" || log "Plotting $out failed"
        publish "$out" "Add $MACHINE $2 results on $1"
    else
        log "FAILED E-run on $1 (see $out/command-*.log)"
    fi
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

# 1. Fair comparison on the paper's own graph: single queries and a batch.
orionet lj p50,batch32 "$BIG_DELTA" "${COMPARE[@]}"
# 2. RMAT (proposal: C1, C2, scaling), full E1-E5, matching the other machines' E1.
experiments rmat18 E1,E2,E3,E4,E5 auto
# 3. soc-LiveJournal1 (proposal: C1, C2, C3): E1-E5 including E4 for C3.
experiments lj E1,E2,E3,E4,E5 "$BIG_DELTA" --thresholds 2048 --caps 20000 --e4-fixed-kernels bids
# 4. Road graph (proposal: contrast case for C1 and C2): E1-E3.
experiments roadca E1,E2,E3 "$BIG_DELTA"
# 5. Optional: the rest of the LiveJournal comparison (1st/99th percentile, unit weights).
orionet lj p01,p99,unit-batch32 "$BIG_DELTA" "${COMPARE[@]}"
# 6. Cross-machine E1 figure, once the teammates' results are in.
git pull -q --rebase --autostash
if [[ -d results/m2/rmat18 && -d results/m3/rmat18 ]]; then
    python3 scripts/plot_results.py machines "results/$MACHINE/rmat18" results/m2/rmat18 results/m3/rmat18 \
        --output results/plots && publish results/plots "Add cross-machine E1 figure"
fi
log "All steps finished"
