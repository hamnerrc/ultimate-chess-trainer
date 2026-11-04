#!/usr/bin/env python3
"""
Simulated source: Stockfish (UCI_LimitStrength at the band's rating) plays
both sides from a random leaf of the band's opening deck (weighted by how
often it is reached) and one or two random positions per game are kept.

UCI_Elo bottoms out at 1320, so below that the engine plays at 1320 and
a share of moves, growing as the rating falls, is replaced by a random
legal move (a crude stand-in for beginner blunders). Strengths are only
approximate: UCI_Elo is calibrated on engine-rating lists, not Lichess.

Usage: python3 -m bm.simulate [--games-per-band N] [--seed S]
"""

import argparse
import json
import random

import chess
import chess.engine

import config
from bm.common import BANDS, LEAVES_JSON, SRC_SIM, board_of, connect_pool, key_of

MAX_PLIES = 180


def play_game(eng, band, leaves, rng, move_time=0.05):
    """One simulated game from a leaf of the band's deck: [(ply, key)] of every position."""
    ls = leaves[str(band)]
    rating = band + 50
    eng.configure({"UCI_LimitStrength": True, "UCI_Elo": max(1320, min(3190, rating))})
    blunder = max(0.0, (1320 - rating) / 920 * 0.2)
    leaf = rng.choices(ls, weights=[l["prob"] for l in ls])[0]
    board = board_of(leaf["key"])
    start_ply = len(leaf["line"])
    positions = []
    while not board.is_game_over(claim_draw=True) and board.ply() < MAX_PLIES:
        positions.append((board.ply() + start_ply, key_of(board)))
        if rng.random() < blunder:
            move = rng.choice(list(board.legal_moves))
        else:
            move = eng.play(board, chess.engine.Limit(time=move_time)).move
        board.push(move)
    return positions


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--games-per-band", type=int, default=40)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--move-time", type=float, default=0.05)
    args = ap.parse_args()
    rng = random.Random(args.seed)
    leaves = json.loads(LEAVES_JSON.read_text())
    conn = connect_pool()
    eng = chess.engine.SimpleEngine.popen_uci(str(config.STOCKFISH_PATH))
    eng.configure({"Threads": 1, "Hash": 64})
    added = 0
    for band in BANDS:
        ls = leaves[str(band)]
        rating = band + 50
        elo = max(1320, min(3190, rating))
        eng.configure({"UCI_LimitStrength": True, "UCI_Elo": elo})
        blunder = max(0.0, (1320 - rating) / 920 * 0.2)
        for g in range(args.games_per_band):
            leaf = rng.choices(ls, weights=[l["prob"] for l in ls])[0]
            board = board_of(leaf["key"])
            start_ply = len(leaf["line"])
            positions = []
            while not board.is_game_over(claim_draw=True) and board.ply() < MAX_PLIES:
                positions.append((board.ply() + start_ply, key_of(board)))
                if rng.random() < blunder:
                    move = rng.choice(list(board.legal_moves))
                else:
                    move = eng.play(board, chess.engine.Limit(time=args.move_time)).move
                board.push(move)
            if len(positions) < 8:
                continue
            for ply, key in rng.sample(positions, 2):
                if board_of(key).legal_moves.count() < 3:
                    continue
                cur = conn.execute(
                    "INSERT OR IGNORE INTO candidates(key, band, source, ply) VALUES (?,?,?,?)",
                    (key, band, SRC_SIM, ply),
                )
                added += cur.rowcount
        conn.commit()
        print(band, "done, total added", added, flush=True)
    eng.quit()


if __name__ == "__main__":
    main()
