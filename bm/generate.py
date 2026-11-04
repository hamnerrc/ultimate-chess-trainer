#!/usr/bin/env python3
"""
Endless pool generator: tops up candidates (new positions drawn from kept
human games, and from Stockfish-vs-Stockfish games at each band's rating)
and labels them. Run it overnight, or let serve.py run it. Safe to stop
and restart at any time; it only appends to data/best_pool.db.

Usage: python3 -m bm.generate [--minutes M] [--threads T] [--human-share 0.6]
"""

import argparse
import json
import random
import time

import chess
import chess.engine

import config
from bm.common import BANDS, LABEL_DEPTH, LEAVES_JSON, SRC_HUMAN, SRC_SIM, connect_pool
from bm.label import label_rows
from bm.simulate import play_game


def add_human(conn, rng, n):
    games_by_band = {}
    for band in BANDS:
        ids = [r[0] for r in conn.execute("SELECT id FROM games WHERE band=?", (band,))]
        if ids:
            games_by_band[band] = ids
    if not games_by_band:
        return 0
    added = 0
    for _ in range(n * 4):
        if added >= n:
            break
        band = rng.choice(list(games_by_band))
        gid = rng.choice(games_by_band[band])
        leaf_ply, moves = conn.execute("SELECT leaf_ply, moves FROM games WHERE id=?", (gid,)).fetchone()
        moves = moves.split()
        if len(moves) < leaf_ply + 4:
            continue
        p = rng.randrange(leaf_ply, len(moves) - 1)
        board = chess.Board()
        for m in moves[:p]:
            board.push_uci(m)
        if board.legal_moves.count() < 3:
            continue
        key = " ".join(board.fen().split()[:4])
        cur = conn.execute(
            "INSERT OR IGNORE INTO candidates(key, band, source, ply, played) VALUES (?,?,?,?,?)",
            (key, band, SRC_HUMAN, p, moves[p]),
        )
        added += cur.rowcount
    conn.commit()
    return added


def add_sim(conn, sim, leaves, rng, games):
    added = 0
    for _ in range(games):
        band = rng.choice(BANDS)
        positions = play_game(sim, band, leaves, rng)
        if len(positions) < 8:
            continue
        for ply, key in rng.sample(positions, 2):
            cur = conn.execute(
                "INSERT OR IGNORE INTO candidates(key, band, source, ply) VALUES (?,?,?,?)",
                (key, band, SRC_SIM, ply),
            )
            added += cur.rowcount
    conn.commit()
    return added


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=None)
    ap.add_argument("--threads", type=int, default=2)
    ap.add_argument("--human-share", type=float, default=0.6)
    ap.add_argument("--depth", type=int, default=LABEL_DEPTH)
    args = ap.parse_args()
    rng = random.Random()
    leaves = json.loads(LEAVES_JSON.read_text())
    conn = connect_pool()
    label = chess.engine.SimpleEngine.popen_uci(str(config.STOCKFISH_PATH))
    label.configure({"Threads": args.threads, "Hash": 256})
    sim = chess.engine.SimpleEngine.popen_uci(str(config.STOCKFISH_PATH))
    sim.configure({"Threads": 1, "Hash": 32})
    start = time.time()
    total = 0
    try:
        while not args.minutes or time.time() - start < args.minutes * 60:
            pending = conn.execute("SELECT COUNT(*) FROM candidates WHERE status=0").fetchone()[0]
            if pending < 40:
                batch = 60
                n_h = round(batch * args.human_share)
                add_human(conn, rng, n_h)
                add_sim(conn, sim, leaves, rng, max(1, (batch - n_h) // 2))
            rows = conn.execute(
                "SELECT key, played FROM candidates WHERE status=0 ORDER BY RANDOM() LIMIT 20"
            ).fetchall()
            d, r = label_rows(conn, label, rows, args.depth)
            total += d
            print(f"labeled {total} new ({(time.time() - start) / 60:.1f} min)", flush=True)
    finally:
        label.quit()
        sim.quit()


if __name__ == "__main__":
    main()
