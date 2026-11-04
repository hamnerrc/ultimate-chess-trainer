"""
Build data/opening_stats.db from a Lichess PGN dump.

Pass 1 streams the PGN and counts move sequences ("e4 e5 Nf3") per
opponent Elo bucket in memory, without any chess logic. Every
PRUNE_EVERY_GAMES games, sequences averaging under one occurrence per
batch since they were first seen are dropped (lossy counting), which
keeps memory bounded while preserving every common line; counts of rare
lines may be slightly low.

Pass 2 replays only the surviving sequences with python-chess and
writes positions/moves tables keyed by FEN. The database is written to
a temporary file and swapped in when the build finishes.
"""

import os
import sqlite3
import time
from collections import defaultdict

import chess
import zstandard as zstd

from config import DATABASE, MAX_GAMES, PGN_PATH, PLIES_TO_PROCESS, PRUNE_EVERY_GAMES

BUILD_PATH = DATABASE.with_suffix(".building.db")

GAME_SEPARATOR = b"\n\n[Event "
READ_SIZE = 64 << 20

RESULTS = {"1-0", "0-1", "1/2-1/2", "*"}
# Enough movetext for PLIES_TO_PROCESS even with clock + eval comments
MOVETEXT_BYTES = 120 * PLIES_TO_PROCESS

# (sequence, opponent_bucket) -> [count, batch first seen, mover half-points,
#  mover expected half-points from the two ratings]
counts: dict[tuple[str, int], list[int]] = {}

# Result tag -> half-points scored by White (2 win, 1 draw, 0 loss)
WHITE_HALF_POINTS = {b"1-0": 2, b"1/2-1/2": 1, b"0-1": 0}


# ------------------------------------------------------------
# Pass 1: count move sequences
# ------------------------------------------------------------


def header_elo(game: bytes, tag: bytes):
    i = game.find(tag)
    if i < 0:
        return None
    i += len(tag)
    try:
        return int(game[i : game.index(b'"', i)])
    except ValueError:  # "?" for unrated / missing
        return None


def header_result(game: bytes):
    i = game.find(b'[Result "')
    if i < 0:
        return None
    i += len(b'[Result "')
    return WHITE_HALF_POINTS.get(game[i : game.find(b'"', i)])


def handle_game(game: bytes, batch: int) -> bool:
    white_elo = header_elo(game, b'[WhiteElo "')
    black_elo = header_elo(game, b'[BlackElo "')
    if white_elo is None or black_elo is None:
        return False
    white_points = header_result(game)
    if white_points is None:  # unfinished game ("*")
        return False
    # Half-points scored by the mover: White on even plies, Black on odd
    mover_points = (white_points, 2 - white_points)
    # ... and expected from the ratings (Elo), so a move's score can be
    # judged against who plays it: strong players' moves score well
    # partly because strong players chose them
    white_expected = 2 / (1 + 10 ** ((black_elo - white_elo) / 400))
    mover_expected = (white_expected, 2 - white_expected)

    headers_end = game.find(b"\n\n")
    if headers_end < 0:
        return False
    start = headers_end + 2
    text = game[start : start + MOVETEXT_BYTES].decode("utf-8", "ignore")
    # Drop {comments} (Lichess never nests them; a comment cut off by the
    # truncation is dropped too)
    text = " ".join(part.split("{", 1)[0] for part in text.split("}"))

    # Mover faces the other player: white moves are filed under
    # black's bucket and vice versa.
    buckets = ((black_elo // 100) * 100, (white_elo // 100) * 100)

    sequence = ""
    ply = 0
    for token in text.split():
        if "." in token:  # move numbers: "1." "1..." "1.e4"
            token = token.rpartition(".")[2]
            if not token:
                continue
        if token in RESULTS or ply >= PLIES_TO_PROCESS:
            break
        if token[0] == "$":  # NAG
            continue
        san = token.rstrip("?!+#")
        sequence = f"{sequence} {san}" if sequence else san

        key = (sequence, buckets[ply & 1])
        entry = counts.get(key)
        if entry is None:
            counts[key] = [1, batch, mover_points[ply & 1], mover_expected[ply & 1]]
        else:
            entry[0] += 1
            entry[2] += mover_points[ply & 1]
            entry[3] += mover_expected[ply & 1]
        ply += 1

    return ply > 0


def prune(batch: int) -> None:
    """Lossy counting: drop entries averaging ≤ 1 per batch since first seen."""
    doomed = [k for k, (c, first, *_) in counts.items() if c <= batch - first + 1]
    for k in doomed:
        del counts[k]


def count_sequences() -> tuple[int, int]:
    games_processed = 0
    games_used = 0
    start = time.time()
    dctx = zstd.ZstdDecompressor()
    done = False

    with open(PGN_PATH, "rb") as compressed_file:
        with dctx.stream_reader(compressed_file, read_size=1 << 22) as reader:
            pending = b""

            while not done:
                chunk = reader.read(READ_SIZE)
                games = (pending + chunk).split(GAME_SEPARATOR)
                # Last piece may be an incomplete game, unless the file ended
                pending = games.pop() if chunk else b""

                for game in games:
                    batch = games_processed // PRUNE_EVERY_GAMES
                    if handle_game(game, batch):
                        games_used += 1
                    games_processed += 1

                    if games_processed % PRUNE_EVERY_GAMES == 0:
                        prune(batch)
                        elapsed = time.time() - start
                        print(
                            f"Processed {games_processed:,} | used {games_used:,} | "
                            f"{len(counts):,} sequences kept | "
                            f"{games_processed / elapsed:,.0f} games/sec | "
                            f"{elapsed / 60:.1f} min",
                            flush=True,
                        )

                    if MAX_GAMES and games_processed >= MAX_GAMES:
                        done = True
                        break

                if not chunk:
                    done = True

    # Final cleanup of one-off tails from the last partial batch
    prune(games_processed // PRUNE_EVERY_GAMES)
    return games_processed, games_used


# ------------------------------------------------------------
# Pass 2: replay surviving sequences and write the database
# ------------------------------------------------------------


def write_database() -> int:
    if BUILD_PATH.exists():
        BUILD_PATH.unlink()
    conn = sqlite3.connect(BUILD_PATH)
    conn.execute("PRAGMA journal_mode=OFF")
    conn.execute("PRAGMA synchronous=OFF")

    conn.execute("""
    CREATE TABLE positions (
        fen TEXT NOT NULL,
        opponent_elo_bucket INTEGER NOT NULL,
        games_reached INTEGER NOT NULL,
        PRIMARY KEY (fen, opponent_elo_bucket)
    )
    """)
    conn.execute("""
    CREATE TABLE moves (
        fen TEXT NOT NULL,
        move TEXT NOT NULL,
        opponent_elo_bucket INTEGER NOT NULL,
        count INTEGER NOT NULL,
        -- half-points scored by the player making the move (win 2, draw 1)
        mover_half_points INTEGER NOT NULL,
        -- half-points the mover was expected to score from the ratings
        mover_expected_half_points REAL NOT NULL,
        PRIMARY KEY (fen, move, opponent_elo_bucket)
    )
    """)

    # sequence -> FEN after it; parents are always resolved first
    fen_after: dict[str, str | None] = {"": chess.STARTING_FEN}
    position_counts = defaultdict(int)
    move_counts = defaultdict(lambda: [0, 0, 0.0])

    for (sequence, bucket), (count, _, half_points, expected) in sorted(
        counts.items(), key=lambda kv: kv[0][0].count(" ")
    ):
        parent, _, san = sequence.rpartition(" ")
        parent_fen = fen_after.get(parent)
        if parent_fen is None:
            continue  # parent pruned or illegal

        if sequence not in fen_after:
            board = chess.Board(parent_fen)
            try:
                move = board.parse_san(san)
            except ValueError:
                fen_after[sequence] = None
                continue
            uci = move.uci()
            board.push(move)
            fen_after[sequence] = board.fen()
            fen_after[(sequence, "uci")] = uci
        elif fen_after[sequence] is None:
            continue

        uci = fen_after[(sequence, "uci")]
        position_counts[(parent_fen, bucket)] += count
        totals = move_counts[(parent_fen, uci, bucket)]
        totals[0] += count
        totals[1] += half_points
        totals[2] += expected

    conn.executemany(
        "INSERT INTO positions VALUES (?, ?, ?)",
        ((fen, bucket, c) for (fen, bucket), c in position_counts.items()),
    )
    conn.executemany(
        "INSERT INTO moves VALUES (?, ?, ?, ?, ?, ?)",
        ((fen, uci, bucket, c, hp, round(e, 2)) for (fen, uci, bucket), (c, hp, e) in move_counts.items()),
    )
    conn.commit()
    conn.close()
    os.replace(BUILD_PATH, DATABASE)
    return len(position_counts)


if __name__ == "__main__":
    start_time = time.time()
    games_processed, games_used = count_sequences()
    print(f"Counting done: {len(counts):,} sequences. Writing database...", flush=True)
    rows = write_database()
    elapsed = time.time() - start_time

    print(f"\n{'=' * 60}\nFINISHED\n{'=' * 60}")
    print(f"Games processed: {games_processed:,}")
    print(f"Games used:      {games_used:,}")
    print(f"Position rows:   {rows:,}")
    print(f"Time:            {elapsed / 60:.1f} minutes")
    print(f"Database:        {DATABASE}")
