# Chess Opening Trainer

Spaced-repetition openings plus a Best Move tab. `web/` is the site (plain JS, no build step); the Python files prepare its data.

- How cards and answers are chosen, and the data pipeline: `README.md`. Read the section you need.
- `web/app.js` openings page · `web/best.js` Best Move tab · `web/srs.js` scheduling · `export_web_data.py` and `bm/` write the data.
- Tests: `node tests/test_srs.js`, then `python3 tests/test_web.py` (openings) or `python3 tests/test_best.py` (Best Move). Both Python ones use headless Chrome.
- Never open `web/data.js` or `web/puzzles/` (blocked in `.claude/settings.json`). They are generated.
- Don't start `build_database.py`, `import_lichess_evals.py`, `export_web_data.py` or `bm.generate` unless asked: they take from many minutes to hours and need local data.
- `publish.sh` commits everything and pushes to `main`: run it only when asked.
- Progress in localStorage is keyed by position. Keep those keys stable.
