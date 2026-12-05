#!/usr/bin/env python3
"""Download/generate the evaluation graphs and prepare them with `ppsp prepare`.

    python3 scripts/fetch_datasets.py --datasets rmat18,lj --root ~/pdc-data

Each dataset NAME ends up in ROOT/NAME/weighted and ROOT/NAME/unit, ready for
scripts/run_experiments.py (--prepared ROOT/NAME/weighted --unit-prepared
ROOT/NAME/unit). Keep ROOT outside the git repository: the files are large.

Datasets
  rmatS   RMAT with 2^S vertices and 16 * 2^S edges, from generate_graph.py
          (the proposal's synthetic skewed graph; S = 18 runs on any laptop,
          S = 20 needs about 8 GB of RAM to generate and prepare)
  lj      soc-LiveJournal1, SNAP (4.85M vertices, 42.9M edges): used by the paper
  orkut   com-orkut, SNAP (3.07M vertices, 117M edges): used by the paper,
          needs roughly 16 GB of RAM to prepare
  roadca  roadNet-CA, SNAP (1.97M vertices, 2.77M edges): high-diameter road
          network. The 9th DIMACS road graphs named in the proposal are no
          longer downloadable, and the paper's OpenStreetMap road graphs are
          33M+ vertices. roadNet-CA has no weights, so it gets the same random
          weights as the social graphs. Pass --road-file to use a DIMACS .gr file.

Weighted copies get uniform random integer weights in [1, 2^18], as in the
paper; unit copies set every weight to 1 (hop distances, for C2/E3).
Queries: 20 pairs each at the 1st/50th/99th distance percentile, batches of
32/64/256 mixed pairs, and 1000 uniform validation pairs (see ppsp prepare).
Standard library only.
"""
import argparse
import gzip
import pathlib
import shutil
import subprocess
import sys
import urllib.request

SNAP = {
    "lj": "https://snap.stanford.edu/data/soc-LiveJournal1.txt.gz",
    "orkut": "https://snap.stanford.edu/data/bigdata/communities/com-orkut.ungraph.txt.gz",
    "roadca": "https://snap.stanford.edu/data/roadNet-CA.txt.gz",
}
PAPER_MAX_WEIGHT = 1 << 18


def run(command):
    print("+", " ".join(map(str, command)), flush=True)
    subprocess.run(list(map(str, command)), check=True)


def download(url, target):
    """Download to target (skipped if a complete copy is already there)."""
    with urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=60) as response:
        size = int(response.headers.get("Content-Length", 0))
    if target.exists() and size and target.stat().st_size == size:
        print(f"Already downloaded: {target}", flush=True)
        return
    print(f"Downloading {url} ({size / 1e6:.0f} MB)", flush=True)
    partial = target.with_suffix(target.suffix + ".part")
    with urllib.request.urlopen(url, timeout=60) as response, partial.open("wb") as out:
        done, step = 0, 0
        while block := response.read(1 << 20):
            out.write(block)
            done += len(block)
            if size and done * 10 // size > step:
                step = done * 10 // size
                print(f"  {step * 10}%", flush=True)
    if size and partial.stat().st_size != size:
        sys.exit(f"Incomplete download of {url}; run the command again")
    partial.rename(target)


def raw_graph(name, folder, args):
    """Return (path, format) of the unprepared input graph for one dataset."""
    if name.startswith("rmat"):
        scale = int(name[4:])
        if not 10 <= scale <= 22:
            sys.exit("RMAT scale must be between 10 and 22, e.g. rmat18")
        graph = folder / f"{name}.graph"
        if not graph.exists():
            run([sys.executable, pathlib.Path(__file__).with_name("generate_graph.py"), "--kind", "rmat",
                 "--vertices", 1 << scale, "--edges", 16 << scale, "--queries", 0,
                 "--seed", args.seed, "--output", graph, "--query-output", folder / f"{name}.unused.queries"])
        return graph, "edge"
    if name == "roadca" and args.road_file:
        return args.road_file.resolve(), "dimacs"
    if name not in SNAP:
        sys.exit(f"Unknown dataset {name}; choose from rmatS, {', '.join(SNAP)}")
    compressed = folder / pathlib.Path(SNAP[name]).name
    text = compressed.with_suffix("")  # strip .gz
    if not text.exists():
        download(SNAP[name], compressed)
        print(f"Decompressing {compressed.name}", flush=True)
        partial = text.with_suffix(text.suffix + ".part")  # an interruption never leaves a truncated graph
        with gzip.open(compressed, "rb") as source, partial.open("wb") as out:
            shutil.copyfileobj(source, out, 1 << 22)
        partial.rename(text)
    return text, "snap"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--datasets", default="rmat18", help="Comma-separated: rmatS, lj, orkut, roadca")
    parser.add_argument("--root", type=pathlib.Path, default=pathlib.Path.home() / "pdc-data")
    parser.add_argument("--binary", type=pathlib.Path, default=pathlib.Path("build/ppsp"))
    parser.add_argument("--road-file", type=pathlib.Path, help="Local DIMACS .gr road graph used for roadca")
    parser.add_argument("--pairs", type=int, default=20, help="Queries per distance percentile")
    parser.add_argument("--seed", type=int, default=20261205)
    parser.add_argument("--keep-raw", action="store_true", help="Keep decompressed SNAP text after preparing")
    args = parser.parse_args()
    binary = args.binary.resolve()
    if not binary.exists():
        sys.exit(f"{binary} not found; run `make` first")
    repository = pathlib.Path(__file__).resolve().parent.parent
    root = args.root.expanduser().resolve()
    if root == repository or repository in root.parents:
        sys.exit("Choose a --root outside the git repository (the graphs are hundreds of MB)")
    for name in [d.strip() for d in args.datasets.split(",") if d.strip()]:
        folder = root / name
        folder.mkdir(parents=True, exist_ok=True)
        kinds = [("weighted", ["--random-weights", PAPER_MAX_WEIGHT]), ("unit", ["--unit"])]
        missing = [(kind, extra) for kind, extra in kinds if not (folder / kind / "manifest.json").exists()]
        if missing:
            graph, fmt = raw_graph(name, folder, args)
            for kind, extra in missing:
                run([binary, "prepare", "--graph", graph, "--format", fmt, "--output", folder / kind,
                     "--pairs", args.pairs, "--seed", args.seed, *extra])
            # The decompressed SNAP text is only an input to prepare; the .gz stays,
            # so it can be re-created. Saves 1-2 GB per social graph.
            if fmt == "snap" and not args.keep_raw:
                graph.unlink(missing_ok=True)
        else:
            print(f"Already prepared: {folder}", flush=True)
        print(f"READY {name}: --prepared {folder / 'weighted'} --unit-prepared {folder / 'unit'}", flush=True)


if __name__ == "__main__":
    main()
