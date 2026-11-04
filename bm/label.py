#!/usr/bin/env python3
"""
Label pool candidates with Stockfish: top MULTIPV moves at LABEL_DEPTH,
plus the human's actual move when it is outside them. Rating independent:
what counts as "good enough" is decided in the browser from these numbers.

Positions where the side to move is lost or won by a wide margin are
rejected (nothing to learn). Resumable: only status-0 rows are processed.

Usage: python3 -m bm.label [--minutes M] [--limit N] [--threads T]
"""

import argparse
import json
import random
import time

import chess
import chess.engine

import config
from bm.common import LABEL_DEPTH, MULTIPV, board_of, connect_pool

REJECT_CP = 800


def label_rows(conn, eng, rows, depth):
    """Label (key, played) rows in place; returns (labeled, rejected)."""
    limit = chess.engine.Limit(depth=depth, time=15)
    done = rejected = 0
    for key, played in rows:
        board = board_of(key)
        info = eng.analyse(board, limit, multipv=MULTIPV)
        moves = []
        for line in info:
            if "pv" not in line:
                continue
            s = line["score"].relative
            moves.append([line["pv"][0].uci(), s.score() if not s.is_mate() else None,
                          s.mate() if s.is_mate() else None])
        top = moves[0] if moves else [None, 0, None]
        lost_or_won = (top[2] is not None and top[2] < 0) or (
            top[1] is not None and abs(top[1]) > REJECT_CP
        )
        if len(moves) < 3 or lost_or_won:
            conn.execute("UPDATE candidates SET status=2 WHERE key=?", (key,))
            rejected += 1
            continue
        result = {"d": depth, "m": moves}
        if played and played not in {m[0] for m in moves}:
            pi = eng.analyse(board, limit, root_moves=[chess.Move.from_uci(played)])
            s = pi["score"].relative
            result["p"] = [played, s.score() if not s.is_mate() else None,
                           s.mate() if s.is_mate() else None]
        conn.execute("UPDATE candidates SET status=1, result=? WHERE key=?",
                     (json.dumps(result), key))
        done += 1
    conn.commit()
    return done, rejected


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=None)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--threads", type=int, default=2)
    ap.add_argument("--depth", type=int, default=LABEL_DEPTH)
    args = ap.parse_args()

    conn = connect_pool()
    eng = chess.engine.SimpleEngine.popen_uci(str(config.STOCKFISH_PATH))
    eng.configure({"Threads": args.threads, "Hash": 256})
    start = time.time()
    done = rejected = 0
    while True:
        if args.limit and done + rejected >= args.limit:
            break
        if args.minutes and time.time() - start > args.minutes * 60:
            break
        rows = conn.execute(
            "SELECT key, played FROM candidates WHERE status=0 ORDER BY RANDOM() LIMIT 50"
        ).fetchall()
        if not rows:
            break
        d, r = label_rows(conn, eng, rows, args.depth)
        done += d
        rejected += r
        print(f"labeled {done}, rejected {rejected}, {(time.time() - start) / 60:.1f} min", flush=True)
    eng.quit()


if __name__ == "__main__":
    main()
