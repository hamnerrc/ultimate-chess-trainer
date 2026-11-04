#!/usr/bin/env python3
"""
Import Lichess cloud evaluations (database.lichess.org/#evals) into the
evaluation cache used by export_web_data.py.

Only positions that can become cards are kept: every position in
data/opening_stats.db and every position one move after them. For each,
the deepest evaluation with at least STOCKFISH_MULTIPV lines is used
(falling back to the deepest one with fewer lines). Positions not in the
file are recorded as missing, so the export analyses them with local
Stockfish instead of asking the Lichess API.

Download first (~22 GB):
  curl -L -C - -o data/lichess_evals/lichess_db_eval.jsonl.zst \\
      https://database.lichess.org/lichess_db_eval.jsonl.zst
"""

import json
import sqlite3
import subprocess
import time

import chess

from config import DATABASE, LICHESS_EVALS_FILE, STOCKFISH_CACHE, STOCKFISH_DEPTH, STOCKFISH_MULTIPV

BATCH = 5000


def position_key(fen: str) -> str:
    return " ".join(fen.split()[:4])


def target_keys() -> set[str]:
    """Positions in the opening database and their children."""
    conn = sqlite3.connect(f"file:{DATABASE}?mode=ro", uri=True)
    keys = set()
    for fen, uci in conn.execute("SELECT DISTINCT fen, move FROM moves"):
        board = chess.Board(fen)
        keys.add(position_key(board.fen()))
        board.push(chess.Move.from_uci(uci))
        keys.add(position_key(board.fen()))
    return keys


def convert(key: str, evals: list) -> tuple[int, list] | None:
    """Best evaluation as (depth, [(uci, cp for side to move, mate), ...])."""
    usable = [e for e in evals if e.get("depth", 0) >= STOCKFISH_DEPTH and e.get("pvs")]
    if not usable:
        return None
    best = max(usable, key=lambda e: (min(len(e["pvs"]), STOCKFISH_MULTIPV), e["depth"]))
    board = chess.Board(key + " 0 1")
    sign = 1 if board.turn == chess.WHITE else -1  # file scores are White's view
    moves = []
    for pv in best["pvs"]:
        line = pv.get("line", "").split()
        if not line:
            continue
        try:
            # Castling comes as king-takes-rook (e1h1); parse_uci normalises it
            uci = board.parse_uci(line[0]).uci()
        except ValueError:
            continue
        if "mate" in pv:
            mate = sign * pv["mate"]
            cp = 100_000 - mate if mate > 0 else -100_000 - mate
        else:
            mate, cp = None, sign * pv["cp"]
        moves.append((uci, cp, mate))
    if not moves:
        return None
    moves.sort(key=lambda m: -m[1])
    return best["depth"], moves


def main() -> None:
    start = time.time()
    keys = target_keys()
    print(f"{len(keys):,} target positions ({time.time() - start:.0f} s)", flush=True)

    db = sqlite3.connect(STOCKFISH_CACHE)
    db.execute("""
        CREATE TABLE IF NOT EXISTS cloud_evals (
            key TEXT PRIMARY KEY,
            depth INTEGER,
            moves TEXT
        )
    """)

    found: dict[str, tuple[int, list]] = {}
    lines = 0
    proc = subprocess.Popen(
        ["zstd", "-dc", str(LICHESS_EVALS_FILE)], stdout=subprocess.PIPE, bufsize=1 << 24
    )
    for raw in proc.stdout:
        lines += 1
        if lines % 20_000_000 == 0:
            print(
                f"  {lines / 1e6:,.0f}M lines | {len(found):,} found | "
                f"{(time.time() - start) / 60:.1f} min",
                flush=True,
            )
        # Lines start with {"fen":"<fen>",
        fen = raw[8 : raw.index(b'"', 8)].decode()
        key = fen
        if key not in keys:
            # The file may give an en passant square with no legal capture
            parts = fen.split()
            if parts[3] == "-":
                continue
            key = " ".join(parts[:3] + ["-"])
            if key not in keys:
                continue
        result = convert(key, json.loads(raw)["evals"])
        if result and (key not in found or result[0] > found[key][0]):
            found[key] = result
    if proc.wait() != 0:
        raise SystemExit("zstd failed: is the download complete?")

    rows = [(k, d, json.dumps(m)) for k, (d, m) in found.items()]
    for i in range(0, len(rows), BATCH):
        db.executemany("INSERT OR REPLACE INTO cloud_evals VALUES (?, ?, ?)", rows[i : i + BATCH])
    # Missing from the file: keep anything the API already returned
    db.executemany(
        "INSERT OR IGNORE INTO cloud_evals VALUES (?, NULL, NULL)",
        ((k,) for k in keys - found.keys()),
    )
    db.commit()

    depths = sorted(d for d, _ in found.values())
    print()
    print(f"Lines read: {lines:,}")
    print(f"Found {len(found):,} of {len(keys):,} target positions")
    if depths:
        print(f"Depth: min {depths[0]}, median {depths[len(depths) // 2]}, max {depths[-1]}")
    print(f"Time: {(time.time() - start) / 60:.1f} min")


if __name__ == "__main__":
    main()
