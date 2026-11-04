#!/usr/bin/env python3
"""
Fit, per rating band and theme, what "good enough" means, from real games.

For each theme (game phase like K+P endgame, middlegame, etc.) and rating band,
finds the threshold where playing at rank <= n beats what opponents of that
rating actually play.

 loss      = win% of the best move - win% of the move, in points (Lichess
             centipawn -> win% curve), measured at the labeling depth
 rank      = 1 + number of moves that are better by more than TIE points
             (near-equal moves share a rank)
 n(band, theme) = smallest n such that COVERAGE of real moves have rank <= n
 cap(band, theme) = COVERAGE quantile of the real moves' loss

COVERAGE = 0.8: the threshold where real players' moves cluster. n and cap
are made monotone in rating per theme: stronger players never get looser
standards.

Writes data/best_calibration.json with per-theme calibration.
Usage: python3 -m bm.calibrate
"""

import json
import sys

import chess

from bm.common import BANDS, ROOT, board_of, connect_pool, score_pct
from bm.themes import THEMES, themes_of

TIE = 0.5
MAX_N = 15
COVERAGE = 0.8
WINDOW = 200
OUT = ROOT / "data" / "best_calibration.json"


def load_samples(conn):
    rows = conn.execute(
        "SELECT key, band, played, result FROM candidates WHERE status=1 AND source=0 AND played IS NOT NULL"
    ).fetchall()
    samples = []
    for key, band, played, result in rows:
        r = json.loads(result)
        moves = r["m"]
        w = [score_pct(cp, mate) for _, cp, mate in moves]
        by_uci = {m[0]: w[i] for i, m in enumerate(moves)}
        if played in by_uci:
            wp = by_uci[played]
        elif r.get("p"):
            wp = score_pct(r["p"][1], r["p"][2])
        else:
            continue
        w0 = max(w)
        losses = [w0 - x for x in w]
        ranks = [1 + sum(1 for y in w if y - x > TIE) for x in w]
        board = board_of(key)
        th = themes_of(board, chess.Move.from_uci(moves[0][0]), moves[0][1], moves[0][2])
        samples.append({
            "band": band, "loss": max(0.0, w0 - wp), "losses": losses, "ranks": ranks,
            "themes": th, "w0": w0,
            "played_rank": 1 + sum(1 for y in w if y - wp > TIE),
        })
    return samples


def kernel(band, center):
    d = abs(band - center)
    return max(0.0, 1 - d / (WINDOW + 100))


def wquantile(values, weights, q):
    pairs = sorted(zip(values, weights))
    total = sum(weights)
    acc = 0.0
    for v, w in pairs:
        acc += w
        if acc >= q * total:
            return v
    return pairs[-1][0]


def pav_nonincreasing(ys, ws):
    """Weighted isotonic regression, non-increasing."""
    blocks = [[y, w, 1] for y, w in zip(ys, ws)]
    out = []
    for b in blocks:
        out.append(b)
        while len(out) > 1 and out[-2][0] < out[-1][0]:
            y2, w2, n2 = out.pop()
            y1, w1, n1 = out.pop()
            out.append([(y1 * w1 + y2 * w2) / (w1 + w2), w1 + w2, n1 + n2])
    res = []
    for y, w, n in out:
        res += [y] * n
    return res


def main():
    conn = connect_pool()
    samples = load_samples(conn)
    if len(samples) < 200:
        print(f"Only {len(samples)} labeled human positions; label more first (python3 -m bm.label).")
        sys.exit(1)
    print(f"{len(samples)} human positions")

    # Per-theme calibration: for each theme, compute n and cap per band
    theme_calibration = {}

    for theme_idx, theme_name in enumerate(THEMES):
        print(f"\n{theme_name}:")

        # Filter samples to only those with this theme
        theme_samples = [s for s in samples if theme_idx in s["themes"]]
        if len(theme_samples) < 50:
            print(f"  Only {len(theme_samples)} positions with this theme, skipping")
            continue

        raw_n, raw_cap, weight = [], [], []
        for b in BANDS:
            sel = [(s, kernel(s["band"], b)) for s in theme_samples if kernel(s["band"], b) > 0]
            if not sel:
                raw_n.append(MAX_N)
                raw_cap.append(20)
                weight.append(0)
                continue

            W = sum(k for _, k in sel)
            weight.append(W)

            # Find rank threshold where we beat opponents
            n_cov = next((n for n in range(1, MAX_N + 1)
                          if sum(k for s, k in sel if s["played_rank"] <= n) / W >= COVERAGE), MAX_N)
            cap = wquantile([s["loss"] for s, _ in sel], [k for _, k in sel], COVERAGE)

            raw_n.append(n_cov)
            raw_cap.append(cap)

        # Make monotone: stronger players never get looser standards
        n_fit = pav_nonincreasing(raw_n, weight)
        cap_fit = pav_nonincreasing(raw_cap, weight)

        theme_calibration[theme_idx] = {
            "name": theme_name,
            "n": [round(x, 2) for x in n_fit],
            "cap": [round(x, 2) for x in cap_fit],
        }

        # Print summary
        for i, b in enumerate(BANDS):
            if weight[i] > 0:
                print(f"  {b:5d}: n={n_fit[i]:5.1f} cap={cap_fit[i]:6.2f}")

    # Global fallback calibration (for themes with too few samples)
    raw_n, raw_cap, weight = [], [], []
    for b in BANDS:
        sel = [(s, kernel(s["band"], b)) for s in samples if kernel(s["band"], b) > 0]
        W = sum(k for _, k in sel)
        weight.append(W)
        n_cov = next((n for n in range(1, MAX_N + 1)
                      if sum(k for s, k in sel if s["played_rank"] <= n) / W >= COVERAGE), MAX_N)
        cap = wquantile([s["loss"] for s, _ in sel], [k for _, k in sel], COVERAGE)
        raw_n.append(n_cov)
        raw_cap.append(cap)
    n_fit = pav_nonincreasing(raw_n, weight)
    cap_fit = pav_nonincreasing(raw_cap, weight)

    # Per-band baseline (what typical players do)
    baseline = {}
    for bi, b in enumerate(BANDS):
        n, cap = round(n_fit[bi]), cap_fit[bi]
        sel = [(s, kernel(s["band"], b)) for s in samples if kernel(s["band"], b) > 0]

        def passes(s):
            return s["played_rank"] <= n and s["loss"] <= cap

        W = sum(k for _, k in sel)
        overall = sum(k * passes(s) for s, k in sel) / W
        table = []
        for ti in range(len(THEMES)):
            tw = sum(k for s, k in sel if ti in s["themes"])
            ts = sum(k * passes(s) for s, k in sel if ti in s["themes"])
            prior = 8.0
            table.append([round((ts + prior * overall) / (tw + prior), 3), round(tw, 1)])
        baseline[str(b)] = table

    out = {
        "bands": [b + 50 for b in BANDS],
        "n": [round(x, 2) for x in n_fit],  # Global fallback
        "cap": [round(x, 2) for x in cap_fit],  # Global fallback
        "tie": TIE,
        "baseline": {str(int(k) + 50): v for k, v in baseline.items()},
        "themes": theme_calibration,  # Per-theme calibration
        "samples": len(samples),
    }
    OUT.write_text(json.dumps(out))
    print("\nGlobal (fallback):")
    print("band   n    cap   pass-rate")
    for i, b in enumerate(BANDS):
        print(f"{b:5d} {n_fit[i]:5.1f} {cap_fit[i]:6.2f}  {baseline[str(b)][0][0]:.2f}")


if __name__ == "__main__":
    main()
