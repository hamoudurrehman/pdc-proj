#!/usr/bin/env python3
"""Build the presentation slides from the measured results.

    python3 scripts/build_slides.py          # docs/presentation/presentation.html + .pdf
    python3 scripts/build_slides.py --no-pdf # HTML only

Uses the same data as the report (scripts/build_report.py), so every number
on a slide is read from results/. The PDF is printed with headless Chrome.
"""
import argparse
import json
import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from build_report import ROOT, build_data, find_chrome  # noqa: E402

SLIDES = ROOT / "docs" / "presentation"


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--no-pdf", action="store_true", help="only write presentation.html")
    args = parser.parse_args()
    template = (SLIDES / "slides.template.html").read_text()
    marker = "/*__DATA__*/null"
    if marker not in template:
        sys.exit("template has no data marker")
    html = template.replace(marker, json.dumps(build_data(), separators=(",", ":")))
    out = SLIDES / "presentation.html"
    out.write_text(html)
    print(f"wrote {out}")
    if args.no_pdf:
        return
    chrome = find_chrome()
    if not chrome:
        sys.exit("Chrome/Chromium not found; open presentation.html and print it to PDF instead")
    subprocess.run([chrome, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                    "--window-size=1280,720", "--virtual-time-budget=15000",
                    f"--print-to-pdf={SLIDES / 'presentation.pdf'}", out.as_uri() + "?print"],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(f"wrote {SLIDES / 'presentation.pdf'}")


if __name__ == "__main__":
    main()
