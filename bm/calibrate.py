#!/usr/bin/env python3
"""
Fit, per rating band, what "good enough" means, from real games.

Definition: a move is good enough at a rating if it is better than the worst
(1 - COVERAGE) of the moves real players of that band actually play, both by
rank and by cost. So at 500 almost anything that is not a blunder passes,
while at 2000+ only near-best moves do, because strong players' own moves
are that good.

 loss      = win% of the best move - win% of the move, in points (Lichess
             centipawn -> win% curve), measured at the labeling depth
 rank      = 1 + number of moves that are better by more than TIE points
             (near-equal moves share a rank)
 n(band)   = smallest n such that COVERAGE of real moves have rank <= n
 cap(band) = COVERAGE quantile of the real moves' loss; it also stops the
             rank rule from accepting a queen blunder when few moves are legal

COVERAGE = 0.8 reproduces the rule of thumb (n about 12 at 1000, 7 at 1500,
4-5 at 2000, 3-4 at 2500) from real data; it is a design choice, not a
measurement. For reference the script also prints n_mean, the largest n for
which playing uniformly among the top n loses no more per move than real
players do. That "beats its peer on average" test is much stricter (n of
2-5), because averages are dominated by small errors.

Samples use human positions from bands within +-200, kernel-weighted. n and
cap are made monotone in rating (pool adjacent violators): stronger players
are never held to a looser standard.

Also computes per band and theme the share of real moves that are
acceptable, which the trainer uses as "what a typical player manages" to
decide where you are weak.

Writes data/best_calibration.json (read by bm.export).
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

    raw_n, raw_cap, raw_lh, raw_nmean, weight = [], [], [], [], []
    for b in BANDS:
        sel = [(s, kernel(s["band"], b)) for s in samples if kernel(s["band"], b) > 0]
        W = sum(k for _, k in sel)
        weight.append(W)
        lh = sum(s["loss"] * k for s, k in sel) / W
        n_cov = next((n for n in range(1, MAX_N + 1)
                      if sum(k for s, k in sel if s["played_rank"] <= n) / W >= COVERAGE), MAX_N)
        cap = wquantile([s["loss"] for s, _ in sel], [k for _, k in sel], COVERAGE)
        n_mean = 1
        for n in range(1, MAX_N + 1):
            tot = 0.0
            for s, k in sel:
                ok = [l for l, r in zip(s["losses"], s["ranks"]) if r <= n]
                tot += k * sum(ok) / len(ok)
            if tot / W <= lh:
                n_mean = n
        raw_n.append(n_cov)
        raw_cap.append(cap)
        raw_lh.append(lh)
        raw_nmean.append(n_mean)
    n_fit = pav_nonincreasing(raw_n, weight)
    cap_fit = pav_nonincreasing(raw_cap, weight)

    # Share of real moves that pass, per band and theme (shrunk toward the band's overall share)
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
        "bands": [b + 50 for b in BANDS],  # rating at the band's centre
        "n": [round(x, 2) for x in n_fit],
        "cap": [round(x, 2) for x in cap_fit],
        "tie": TIE,
        "baseline": {str(int(k) + 50): v for k, v in baseline.items()},
        "samples": len(samples),
    }
    OUT.write_text(json.dumps(out))
    print("band   L_h  n_mean n(raw) n    cap(raw) cap   pass-rate")
    for i, b in enumerate(BANDS):
        print(f"{b:5d} {raw_lh[i]:5.2f} {raw_nmean[i]:5d} {raw_n[i]:5d} {n_fit[i]:5.1f} {raw_cap[i]:7.2f} {cap_fit[i]:6.2f}  "
              f"{baseline[str(b)][0][0]:.2f}")


if __name__ == "__main__":
    main()
