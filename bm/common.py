"""Shared helpers for the Best Move tab pipeline."""

import json
import math
import sqlite3
import sys
from pathlib import Path

import chess

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import config  # noqa: E402

POOL_DB = config.DATA_DIR / "best_pool.db"
LEAVES_JSON = config.DATA_DIR / "best_leaves.json"
BANDS = list(range(400, 2501, 100))

MULTIPV = 12
LABEL_DEPTH = 14

SRC_HUMAN, SRC_SIM = 0, 1


def key_of(board: chess.Board) -> str:
    """Position key used everywhere: FEN without clocks (same as data.js)."""
    return " ".join(board.fen().split()[:4])


def board_of(key: str) -> chess.Board:
    return chess.Board(key + " 0 1")


def win_pct(cp: float) -> float:
    """Lichess's centipawn -> win% curve (0..100)."""
    return 50 + 50 * (2 / (1 + math.exp(-0.00368208 * cp)) - 1)


def score_pct(cp, mate) -> float:
    """Win% for the side to move from an engine score."""
    if mate is not None:
        return 100.0 if mate > 0 else 0.0
    return win_pct(cp)


def connect_pool() -> sqlite3.Connection:
    conn = sqlite3.connect(POOL_DB, timeout=60)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS candidates (
            key TEXT PRIMARY KEY,
            band INTEGER NOT NULL,
            source INTEGER NOT NULL,
            ply INTEGER NOT NULL,
            played TEXT,
            status INTEGER NOT NULL DEFAULT 0,  -- 0 new, 1 labeled, 2 rejected
            result TEXT                         -- JSON once labeled
        )"""
    )
    conn.execute("CREATE INDEX IF NOT EXISTS cand_status ON candidates(status, band)")
    # Kept human games: more positions can be drawn from them any time
    conn.execute(
        """CREATE TABLE IF NOT EXISTS games (
            id INTEGER PRIMARY KEY,
            band INTEGER NOT NULL,
            leaf_ply INTEGER NOT NULL,
            moves TEXT NOT NULL                 -- space-separated UCI
        )"""
    )
    return conn
