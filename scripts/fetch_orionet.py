#!/usr/bin/env python3
"""Fetch/check the authors' ORIGINAL Orionet + its pinned ParlayLib submodule.

python3 scripts/fetch_orionet.py      # clone if absent, verify immutable revisions
python3 scripts/fetch_orionet.py --check  # offline check; never resets local edits
make orionet                        # one CLI with both implementations
"""
import argparse
import hashlib
import json
import pathlib
import subprocess

ORIONET = "c4acb32098df6b7c81247655947b8228e8f924b0"
PARLAY = "c655b8f3c127bd3c93918d1548db0ca5989cffa0"
ROOT = pathlib.Path(__file__).resolve().parents[1]


def git(directory, *args):
    return subprocess.check_output(["git", "-C", str(directory), *args], text=True).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    repo = ROOT / "external/Orionet"
    if not repo.exists():
        if args.check:
            parser.error("Missing checkout; run python3 scripts/fetch_orionet.py")
        repo.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", "https://github.com/ucrparlay/Orionet.git", str(repo)], check=True)
        subprocess.run(["git", "-C", str(repo), "checkout", "--detach", ORIONET], check=True)
    if git(repo, "rev-parse", "HEAD") != ORIONET:
        parser.error("Orionet revision differs from the pinned version; existing checkout was not changed")
    if not args.check:
        subprocess.run(["git", "-C", str(repo), "submodule", "update", "--init", "--recursive"], check=True)
    parlay = repo / "parlaylib"
    if git(parlay, "rev-parse", "HEAD") != PARLAY:
        parser.error("ParlayLib revision differs from the pinned submodule")
    for directory in [repo, parlay]:
        if git(directory, "diff", "--name-only", "HEAD"):
            parser.error(f"Tracked upstream files changed in {directory}; original-reference comparison requires clean sources")
    manifest = dict(orionet_repository="https://github.com/ucrparlay/Orionet", orionet_commit=ORIONET,
                    parlay_repository="https://github.com/cmuparlay/parlaylib", parlay_commit=PARLAY,
                    original_kernel_files_changed=False,
                    orionet_license="No license file supplied at the pinned Orionet root; preserve author attribution",
                    parlay_license="MIT; see external/Orionet/parlaylib/LICENSE",
                    adapter_notes=["Original single-query API reset() called for each query, included in timing",
                        "Identity queries return 0 in the adapter", "Conservative uint32 range checks",
                        "Original Multi-BiDS partitioned at no more than 31 distinct endpoints",
                        "All algorithms share our graph loader, CLI, query order and independent verifier"])
    manifest["kernel_sha256"] = {name: hashlib.sha256((repo / name).read_bytes()).hexdigest()
                                for name in ["ppsp.h", "multi_ppsp.h", "graph.h", "hashbag.h", "utils.h"]}
    (ROOT / "external/orionet-source.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print("PASS original Orionet/ParlayLib pinned revisions and unchanged tracked source")


if __name__ == "__main__":
    main()
