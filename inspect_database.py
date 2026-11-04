import sqlite3
import chess

from config import DATABASE as DATABASE_PATH

conn = sqlite3.connect(DATABASE_PATH)


def section(title):
    print()
    print("=" * 60)
    print(title)
    print("=" * 60)


# ------------------------------------------------------------
# Schema
# ------------------------------------------------------------

section("DATABASE SCHEMA")

for table in ("positions", "moves"):
    columns = conn.execute(f"PRAGMA table_info({table})").fetchall()

    print(f"\n{table}:")
    for column in columns:
        print(f"  {column[1]:25} {column[2]}")


# ------------------------------------------------------------
# Basic counts
# ------------------------------------------------------------

section("DATABASE SIZE")

position_rows = conn.execute("SELECT COUNT(*) FROM positions").fetchone()[0]

move_rows = conn.execute("SELECT COUNT(*) FROM moves").fetchone()[0]

position_reaches = conn.execute("SELECT SUM(games_reached) FROM positions").fetchone()[
    0
]

move_observations = conn.execute("SELECT SUM(count) FROM moves").fetchone()[0]

print(f"Position/Elo combinations: {position_rows:,}")
print(f"Position/move/Elo combinations: {move_rows:,}")
print(f"Total position reaches: {position_reaches:,}")
print(f"Total move observations: {move_observations:,}")


# ------------------------------------------------------------
# Elo distribution
# ------------------------------------------------------------

section("OPPONENT ELO DISTRIBUTION")

rows = conn.execute("""
    SELECT
        opponent_elo_bucket,
        SUM(games_reached)
    FROM positions
    GROUP BY opponent_elo_bucket
    ORDER BY opponent_elo_bucket
""").fetchall()

for bucket, count in rows:
    print(f"{bucket:4d}-{bucket + 99:4d}: " f"{count:12,}")


# ------------------------------------------------------------
# Starting position
# ------------------------------------------------------------

starting_fen = chess.Board().fen()

section("STARTING POSITION")

rows = conn.execute(
    """
    SELECT
        opponent_elo_bucket,
        games_reached
    FROM positions
    WHERE fen = ?
    ORDER BY opponent_elo_bucket
""",
    (starting_fen,),
).fetchall()

for bucket, count in rows:
    print(f"Elo {bucket:4d}-{bucket + 99:4d}: " f"{count:10,} games")


# ------------------------------------------------------------
# Starting moves by Elo
# ------------------------------------------------------------

section("STARTING MOVES BY ELO")

buckets = [
    row[0]
    for row in conn.execute(
        """
        SELECT DISTINCT opponent_elo_bucket
        FROM moves
        WHERE fen = ?
        ORDER BY opponent_elo_bucket
    """,
        (starting_fen,),
    )
]

for bucket in buckets:

    rows = conn.execute(
        """
        SELECT
            move,
            count
        FROM moves
        WHERE fen = ?
          AND opponent_elo_bucket = ?
        ORDER BY count DESC
        LIMIT 10
    """,
        (starting_fen, bucket),
    ).fetchall()

    total = sum(count for _, count in rows)

    print()
    print(f"Elo {bucket}-{bucket + 99}:")

    for move, count in rows:
        percentage = count / total * 100 if total else 0

        print(f"  {move:6} " f"{count:8,} " f"({percentage:5.1f}%)")


# ------------------------------------------------------------
# Overall starting moves
# ------------------------------------------------------------

section("OVERALL STARTING MOVES")

rows = conn.execute(
    """
    SELECT
        move,
        SUM(count) AS total
    FROM moves
    WHERE fen = ?
    GROUP BY move
    ORDER BY total DESC
    LIMIT 20
""",
    (starting_fen,),
).fetchall()

total = sum(count for _, count in rows)

for move, count in rows:
    percentage = count / total * 100 if total else 0

    print(f"{move:6} " f"{count:10,} " f"({percentage:5.2f}%)")


# ------------------------------------------------------------
# Most common positions
# ------------------------------------------------------------

section("MOST COMMON POSITIONS")

rows = conn.execute("""
    SELECT
        fen,
        SUM(games_reached) AS total
    FROM positions
    GROUP BY fen
    ORDER BY total DESC
    LIMIT 15
""").fetchall()

for i, (fen, count) in enumerate(rows, 1):

    board = chess.Board(fen)

    print()
    print(f"{i:2}. {count:,} reaches")
    print(fen)
    print(board)


# ------------------------------------------------------------
# Move consistency
# ------------------------------------------------------------

section("CONSISTENCY CHECK")

# For every position/Elo combination, all games reaching
# that position should have exactly one recorded next move.

bad_rows = conn.execute("""
    SELECT
        p.fen,
        p.opponent_elo_bucket,
        p.games_reached,
        COALESCE(SUM(m.count), 0) AS move_total
    FROM positions p
    LEFT JOIN moves m
        ON p.fen = m.fen
        AND p.opponent_elo_bucket = m.opponent_elo_bucket
    GROUP BY
        p.fen,
        p.opponent_elo_bucket
    HAVING p.games_reached != move_total
    LIMIT 20
""").fetchall()

if not bad_rows:
    print("PASS: position counts match move counts.")
else:
    print(f"FAIL: found {len(bad_rows)} mismatches " f"(showing up to 20).")

    for fen, bucket, positions_count, moves_count in bad_rows:
        print(
            f"Elo {bucket}-{bucket + 99}: "
            f"positions={positions_count:,}, "
            f"moves={moves_count:,}"
        )


# ------------------------------------------------------------
# Move legality check
# ------------------------------------------------------------

section("MOVE LEGALITY CHECK")

illegal = 0

rows = conn.execute("""
    SELECT fen, move
    FROM moves
    LIMIT 10000
""").fetchall()

for fen, move_uci in rows:

    try:
        board = chess.Board(fen)
        move = chess.Move.from_uci(move_uci)

        if move not in board.legal_moves:
            illegal += 1
            print(f"ILLEGAL: {move_uci} " f"from {fen}")

    except Exception:
        illegal += 1
        print(f"INVALID: {move_uci} " f"from {fen}")

if illegal == 0:
    print(f"PASS: checked {len(rows):,} move records; " f"all were legal.")
else:
    print(f"FAIL: {illegal} illegal/invalid moves found.")


# ------------------------------------------------------------
# Card-generation readiness
# ------------------------------------------------------------

section("CARD GENERATION READINESS")

checks = []

checks.append((position_rows > 0, "Positions exist"))

checks.append((move_rows > 0, "Moves exist"))

checks.append(
    (position_reaches == move_observations, "Position reaches equal move observations")
)

checks.append((not bad_rows, "Every position/Elo bucket has matching move counts"))

checks.append((illegal == 0, "Sampled moves are legal"))

checks.append((len(buckets) > 1, "Multiple opponent Elo buckets exist"))

for passed, description in checks:
    print(f"[{'PASS' if passed else 'FAIL'}] {description}")


all_passed = all(passed for passed, _ in checks)

print()

if all_passed:
    print("DATABASE READY FOR CARD GENERATION.")
else:
    print("DATABASE HAS ISSUES — DO NOT GENERATE CARDS YET.")


conn.close()
