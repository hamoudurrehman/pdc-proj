#!/usr/bin/env bash
# One command per machine: build, test, prepare data, run E1-E5, plot.
#
#   scripts/run_machine.sh m2                         # RMAT scale 18; E1,E2,E3,E5
#   scripts/run_machine.sh m3 rmat18,lj               # also soc-LiveJournal1
#   scripts/run_machine.sh m1 rmat18 E1,E2,E3,E4,E5   # full set (main machine)
#
# E4 (batch scheduling sweep) is the slow one; the proposal repeats only E1 on
# all three machines, so the default set leaves E4 to the main machine.
# Results go to results/<machine>/<dataset>/ (commit these), graphs go to
# $PDC_DATA (default ~/pdc-data, outside the repository; never commit them).
# Thread counts: 1, 2, 4, ... up to the number of logical CPUs, plus that number.
# Build flags follow the proposal: -O3 -march=native -fopenmp (make native).
set -euo pipefail

if [[ $# -lt 1 || $1 == -h || $1 == --help ]]; then
    sed -n '2,15p' "$0"; exit 1
fi
machine=$1
datasets=${2:-rmat18}
experiments=${3:-E1,E2,E3,E5}
data_root=${PDC_DATA:-$HOME/pdc-data}
cd "$(dirname "$0")/.."

logical=$(nproc)
threads=1
t=2
while (( t < logical )); do threads+=",$t"; t=$(( t * 2 )); done
(( logical > 1 )) && threads+=",$logical"

echo "== machine=$machine datasets=$datasets experiments=$experiments threads=$threads data=$data_root"
make
make native
make test
python3 scripts/fetch_datasets.py --datasets "$datasets" --root "$data_root"

IFS=, read -ra names <<< "$datasets"
for name in "${names[@]}"; do
    out="results/$machine/$name"
    echo "== E1-E5 on $name -> $out (this takes a while; progress below)"
    python3 scripts/run_experiments.py --binary build/ppsp-native \
        --prepared "$data_root/$name/weighted" --unit-prepared "$data_root/$name/unit" \
        --output "$out" --threads "$threads" --experiments "$experiments"
    if python3 -c "import matplotlib" 2>/dev/null; then
        python3 scripts/plot_results.py experiments "$out"
    else
        echo "matplotlib missing: plots skipped (python3 -m pip install --user matplotlib, then"
        echo "  python3 scripts/plot_results.py experiments $out)"
    fi
done
echo "== DONE. Commit with: git add results/$machine && git commit -m \"Add $machine results\" && git push"
