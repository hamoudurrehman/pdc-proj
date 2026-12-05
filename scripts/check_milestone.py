#!/usr/bin/env python3
"""Local acceptance run for the code commitments in slides 5-10.

Called by `make milestone2` after the core/CLI tests. Validates 1,000 pairs on
each of two graph families in weighted and unit-weight form, then exercises the
complete E1-E5 workflow on the small prepared fixture. This does not claim that
the proposed scale-20/22, LiveJournal or three-laptop experiments were performed.
"""
import argparse
import json
import pathlib
import subprocess
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=pathlib.Path, default=pathlib.Path("build/ppsp"))
    parser.add_argument("--output", type=pathlib.Path, default=pathlib.Path("results/milestone2"))
    parser.add_argument("--threads", default="1,2,4,8")
    args = parser.parse_args()
    binary = str(args.binary.resolve())
    scripts = pathlib.Path(__file__).resolve().parent
    root = args.output.resolve()
    root.mkdir(parents=True, exist_ok=True)
    state = dict(complete=False, graph_validation=[], workflow_smoke=False)
    summary = root / "acceptance.json"
    summary.write_text(json.dumps(state, indent=2) + "\n")

    def execute(command, log):
        with log.open("w") as stream:
            result = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT, timeout=1800)
        if result.returncode:
            raise RuntimeError(f"Check failed; see {log}")

    for kind, n in [("rmat", 200), ("grid", 196)]:
        graph, queries = root / (kind + ".graph"), root / (kind + ".queries")
        command = [sys.executable, str(scripts / "generate_graph.py"), "--kind", kind,
                   "--vertices", str(n), "--queries", "1000", "--max-weight", "262144",
                   "--output", str(graph), "--query-output", str(queries)]
        if kind == "rmat":
            command += ["--edges", "800", "--connected"]
        execute(command, root / (kind + "-generation.log"))
        for unit in [False, True]:
            name = kind + ("-unit" if unit else "-weighted")
            output = root / (name + "-validation.json")
            command = [sys.executable, str(scripts / "validate.py"), "--binary", binary,
                       "--graph", str(graph), "--queries", str(queries), "--threads", args.threads,
                       "--output", str(output)]
            if unit:
                command.append("--unit")
            execute(command, root / (name + "-validation.log"))
            result = json.loads(output.read_text())
            state["graph_validation"].append(dict(graph=name, queries=result["query_count"],
                distance_comparisons=result["distance_comparisons"], passed=result["passed"]))
            summary.write_text(json.dumps(state, indent=2) + "\n")
            print(f"PASS {name}: {result['query_count']} pairs across all applicable modes", flush=True)
    prepared, unit_prepared = root / "prepared", root / "prepared-unit"
    for folder, extra in [(prepared, []), (unit_prepared, ["--unit"])]:
        execute([binary, "prepare", "--graph", str(root / "rmat.graph"), "--output", str(folder),
                 "--pairs", "20", "--random-queries", "1000", *extra], root / (folder.name + ".log"))
    execute([sys.executable, str(scripts / "run_experiments.py"), "--binary", binary,
             "--prepared", str(prepared), "--unit-prepared", str(unit_prepared),
             "--output", str(root / "experiments-smoke"), "--smoke"], root / "experiments-smoke.log")
    state["workflow_smoke"] = True
    state["complete"] = True
    state["distance_comparisons"] = sum(r["distance_comparisons"] for r in state["graph_validation"])
    summary.write_text(json.dumps(state, indent=2) + "\n")
    print(f"PASS local milestone code acceptance: {state['distance_comparisons']} additional checked distances and E1-E5 smoke workflow")


if __name__ == "__main__":
    main()
