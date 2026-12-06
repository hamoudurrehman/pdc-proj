#!/usr/bin/env python3
"""Build the final report from the measured results.

    python3 scripts/build_report.py          # docs/report/report.html + report.pdf
    python3 scripts/build_report.py --no-pdf # HTML only

The HTML is self-contained: every number in its figures and tables is read
here from results/ and embedded as JSON, so nothing is typed in by hand.
The PDF is printed from the same page with headless Chrome or Chromium.
"""
import argparse
import csv
import json
import pathlib
import shutil
import statistics
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"
REPORT = ROOT / "docs" / "report"

# (machine key, graph key, results folder). Machine keys are the CPU models.
E1_SOURCES = [("i7", "rmat18", "m1/rmat18"), ("i5", "rmat18", "m3/rmat18"),
              ("i7", "lj", "m1/lj"), ("i7", "roadca", "m1/roadca")]
E3_SOURCES = [("i7", "rmat18", "m1/rmat18"), ("i5", "rmat18", "m3/rmat18"),
              ("i7", "lj", "m1/lj-batch"), ("i7", "roadca", "m1/roadca")]
E4_SOURCES = [("i7", "rmat18", "m1/rmat18"), ("i7", "lj", "m1/lj-e4")]
E5_SOURCES = [("i7", "rmat18", "m1/rmat18"), ("i5", "rmat18", "m3/rmat18"),
              ("i7", "lj", "m1/lj-e4")]


def number(text):
    try:
        value = float(text)
    except (TypeError, ValueError):
        return text
    return int(value) if value.is_integer() and "." not in str(text) else value


def read_csv(path):
    with open(path, newline="") as handle:
        return [{key: number(value) for key, value in row.items()} for row in csv.DictReader(handle)]


def tagged(sources, name):
    rows = []
    for machine, graph, folder in sources:
        path = RESULTS / folder / "plots" / name
        if not path.exists():
            sys.exit(f"missing {path}")
        rows += [{"machine": machine, "graph": graph, **row} for row in read_csv(path)]
    return rows


def e4_rows():
    """Median of the timed runs for every E4 configuration (both sweeps)."""
    rows = []
    for machine, graph, folder in E4_SOURCES:
        groups = {}
        for name in ("E4-fixed.csv", "E4-adaptive.csv"):
            for row in read_csv(RESULTS / folder / name):
                key = (row["algorithm"], row["batch_kernel"], row["threads"], row["threshold"],
                       row["schedule"], row["delta"])
                groups.setdefault(key, []).append(row)
        for (policy, kernel, threads, threshold, schedule, delta), runs in sorted(groups.items()):
            seconds = statistics.median(run["seconds"] for run in runs)
            rows.append({"machine": machine, "graph": graph, "policy": policy, "kernel": kernel,
                         "threads": threads, "threshold": threshold, "schedule": schedule,
                         "delta": delta, "seconds": seconds, "qps": 64 / seconds,
                         "edges": runs[0]["edges_scanned"], "deferred": runs[0]["deferred_queries"],
                         "parallel_rounds": runs[0]["parallel_rounds"], "runs": len(runs)})
    return rows


def orionet_rows():
    rows, timeouts = [], []
    for workload in ("p50", "batch32"):
        data = json.loads((RESULTS / "orionet" / "lj" / f"{workload}.json").read_text())
        for record in data["records"]:
            if record.get("timed_out") or record.get("median_seconds") is None:
                continue  # listed in timed_out below
            rows.append({"workload": workload, "algorithm": record["algorithm"],
                         "threads": record["threads"], "delta": record["delta"],
                         "seconds": record["median_seconds"], "verified": record["verified"],
                         "kernel": record.get("batch_kernel"),
                         "guard": record.get("upstream_range_guard", "none")})
        timeouts += [{"workload": workload, **entry} for entry in data.get("timed_out", [])]
    return rows, timeouts


def c2_check_rows():
    """Sequential bidirectional Dijkstra vs C2 on the same unit-weight 32-query batches (i7)."""
    rows = []
    for graph in ("rmat18", "lj"):
        path = RESULTS / "m1" / "c2-bidir-check" / f"{graph}-batch32.csv"
        if not path.exists():
            sys.exit(f"missing {path}")
        groups = {}
        for row in read_csv(path):
            groups.setdefault((row["algorithm"], row["threads"]), []).append(row)
        for (algorithm, threads), runs in sorted(groups.items()):
            rows.append({"machine": "i7", "graph": graph, "batch": 32, "algorithm": algorithm,
                         "threads": threads, "seconds": statistics.median(r["seconds"] for r in runs),
                         "edges": runs[0]["edges_scanned"]})
    return rows


def validation():
    out = {}
    for kind in ("weighted", "unit"):
        data = json.loads((RESULTS / "m1" / "rmat18" / f"validation-{kind}.json").read_text())
        out[kind] = {"passed": data["passed"], "queries": data["query_count"],
                     "comparisons": data["distance_comparisons"],
                     "algorithms": sorted({r["algorithm"] for r in data["records"]})}
    out["sanitizers"] = json.loads((RESULTS / "milestone2" / "sanitizers.json").read_text())
    out["acceptance"] = json.loads((RESULTS / "milestone2" / "acceptance.json").read_text())
    return out


def unverified_runs():
    """Count measured records whose distances were not checked (should be 0)."""
    bad = 0
    for path in [*RESULTS.glob("m[0-9]*/**/*.json"), *RESULTS.glob("orionet/**/*.json")]:
        if path.name in ("execution.json",) or "milestone2" in path.parts:
            continue
        data = json.loads(path.read_text())
        for record in data.get("records", []) if isinstance(data, dict) else []:
            if record.get("median_seconds") is not None and not record.get("verified"):
                bad += 1
    return bad


def build_data():
    orionet, timeouts = orionet_rows()
    return {"e1": tagged(E1_SOURCES, "E1-E2.csv"), "e3": tagged(E3_SOURCES, "E3.csv"),
            "e4": e4_rows(), "e5": tagged(E5_SOURCES, "E5.csv"), "orionet": orionet,
            "orionet_timeouts": timeouts, "c2check": c2_check_rows(), "validation": validation(),
            "unverified": unverified_runs()}


def find_chrome():
    for name in ("google-chrome", "chromium", "chromium-browser", "chrome"):
        path = shutil.which(name)
        if path:
            return path
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--no-pdf", action="store_true", help="only write report.html")
    args = parser.parse_args()
    template = (REPORT / "report.template.html").read_text()
    marker = "/*__DATA__*/null"
    if marker not in template:
        sys.exit("template has no data marker")
    data = build_data()
    html = template.replace(marker, json.dumps(data, separators=(",", ":")))
    (REPORT / "report.html").write_text(html)
    print(f"wrote {REPORT / 'report.html'} ({len(html) // 1024} KiB, "
          f"{data['unverified']} unverified timed runs)")
    if args.no_pdf:
        return
    chrome = find_chrome()
    if not chrome:
        sys.exit("Chrome/Chromium not found; open report.html and print it to PDF instead")
    # A4 at 96 dpi so the figures are drawn at the printed width.
    subprocess.run([chrome, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                    "--window-size=794,1123", "--virtual-time-budget=15000",
                    f"--print-to-pdf={REPORT / 'report.pdf'}",
                    (REPORT / "report.html").as_uri() + "?print"],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(f"wrote {REPORT / 'report.pdf'}")


if __name__ == "__main__":
    main()
