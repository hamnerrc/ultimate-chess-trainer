#!/bin/sh
# Refit calibration, re-export the pool, and push the site to GitHub Pages.
# Never touches data/ (ignored): generation keeps running locally.
set -e
cd "$(dirname "$0")"
python3 -m bm.calibrate
python3 -m bm.export
node tests/test_srs.js
python3 tests/test_web.py | tail -1
python3 tests/test_best.py | tail -1
git add -A
git commit -m "Update Best Move pool ($(date +%Y-%m-%d))" || true
git push origin main
