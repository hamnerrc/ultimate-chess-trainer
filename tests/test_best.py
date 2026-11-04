#!/usr/bin/env python3
"""
End-to-end test of the website in headless Chrome: a first visit that
answers cards, then a reload with a different rating. Uses a temporary
copy of web/ and a throwaway browser profile.
Run: python3 tests/test_best.py
"""

import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def run_phase(site: Path, profile: Path, phase: int) -> list[str]:
    html = (ROOT / "web" / "index.html").read_text()
    test_js = (ROOT / "tests" / "best_test.js").read_text()
    html = html.replace(
        '<script src="best.js?v=1"></script>',
        f'<script src="best.js?v=1"></script>\n<script>const PHASE = {phase};\n{test_js}</script>',
    )
    (site / "index.html").write_text(html)
    # Chrome prints the DOM but may not exit with a custom profile, so
    # read until the document ends and then stop it.
    proc = subprocess.Popen(
        [
            CHROME, "--headless", "--disable-gpu", f"--user-data-dir={profile}",
            "--no-first-run", "--disable-extensions",
            "--virtual-time-budget=30000", "--dump-dom", (site / "index.html").as_uri(),
        ],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
    )
    dom = ""
    for line in proc.stdout:
        dom += line
        if "</html>" in line:
            break
    proc.terminate()
    proc.wait(timeout=60)
    m = re.search(r'data-test-result="([^"]*)"', dom)
    if not m:
        return ["FAIL no test result in page (script error?)"]
    return json.loads(m.group(1).replace("&quot;", '"').replace("&amp;", "&"))


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        site = Path(tmp) / "web"
        shutil.copytree(ROOT / "web", site)
        profile = Path(tmp) / "profile"
        results = run_phase(site, profile, 1) + run_phase(site, profile, 2)
    for line in results:
        print(line)
    failed = [r for r in results if r.startswith("FAIL")]
    print("ALL BEST MOVE TESTS PASSED" if not failed else f"{len(failed)} failures")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
