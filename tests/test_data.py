#!/usr/bin/env python3
"""
Integrity checks for web/data.js (run after export_web_data.py).
Run: python3 tests/test_data.py
"""

import json
import random
import sqlite3
import sys
from pathlib import Path

import chess
import chess.engine

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402

SAMPLE_FOR_STOCKFISH = 50
failures = []


def fail(msg):
    failures.append(msg)


def key_of(board: chess.Board) -> str:
    return " ".join(board.fen().split()[:4])


def main() -> int:
    text = config.WEB_DATA_FILE.read_text()
    data = json.loads(text[text.index("=") + 1 :].strip().rstrip(";"))
    cards = data["cards"]
    by_key = {c[0]: c for c in cards}

    if len(by_key) != len(cards):
        fail("duplicate card keys")

    for key, best, san, cp, mate, line, last, others, depth, source, notes in cards:
        if source not in ("cloud", "local") or depth < config.STOCKFISH_DEPTH:
            fail(f"{key}: bad source/depth {source} {depth}")
        # Caption notes: one per candidate, names index the openings list
        if len(notes) != 1 + len(others):
            fail(f"{key}: {len(notes)} notes for {1 + len(others)} moves")
        for name_index, what in notes:
            if not (name_index == -1 or 0 <= name_index < len(data["openings"])) or not isinstance(what, str):
                fail(f"{key}: bad note {name_index} {what!r}")
        board = chess.Board(key + " 0 1")

        # Every candidate answer is a legal move with the right SAN
        legal = True
        for uci, s, c, _ in [(best, san, cp, mate)] + [tuple(o) for o in others]:
            move = chess.Move.from_uci(uci)
            if move not in board.legal_moves:
                fail(f"{key}: candidate {uci} illegal")
                legal = False
            elif board.san(move) != s:
                fail(f"{key}: SAN {s} != {board.san(move)}")
            if c > cp:
                fail(f"{key}: candidate {uci} scores above the top move")
        if not legal:
            continue

        # Replaying the line from the start reaches exactly this position,
        # the last move matches, and every move by the card's side was one
        # of Stockfish's candidates for that earlier card.
        replay = chess.Board()
        you = board.turn
        ok = True
        for ply, s in enumerate(line):
            try:
                m = replay.parse_san(s)
            except ValueError:
                fail(f"{key}: line move {s} illegal at ply {ply}")
                ok = False
                break
            if replay.turn == you:
                earlier = by_key.get(key_of(replay))
                if earlier is None:
                    fail(f"{key}: your earlier position at ply {ply} has no card")
                elif m.uci() not in [earlier[1]] + [o[0] for o in earlier[7]]:
                    fail(f"{key}: line plays {s} at ply {ply}, not a Stockfish candidate")
            replay.push(m)
        if ok:
            if key_of(replay) != key:
                fail(f"{key}: line {' '.join(line)} reaches {key_of(replay)}")
            if (last or None) != (replay.move_stack[-1].uci() if replay.move_stack else None):
                fail(f"{key}: last move {last} does not match line")

    # Rankings: valid indices, no repeats, probabilities non-increasing,
    # within MAX_CARDS, and a card's side matches the path parity.
    for band, ranked in data["bands"].items():
        if len(ranked) > data["maxCards"]:
            fail(f"band {band}: {len(ranked)} > maxCards")
        idx = [e[0] for e in ranked]
        if len(set(idx)) != len(idx):
            fail(f"band {band}: repeated card")
        probs = [e[1] for e in ranked]
        if any(b > a * 1.0001 for a, b in zip(probs, probs[1:])):
            fail(f"band {band}: probabilities not in decreasing order")
        if any(i >= len(cards) for i in idx):
            fail(f"band {band}: index out of range")
        if probs and probs[0] > 0.5 + 1e-9:
            fail(f"band {band}: probability above 0.5")
        for e in ranked:
            if len(e) == 2 or e[0] >= len(cards):
                continue
            if len(e) != 5 or not 1 <= e[2] <= len(cards[e[0]][7]):
                fail(f"band {band}: bad answer choice {e}")
            elif cards[e[0]][3] - cards[e[0]][7][e[2] - 1][2] > config.MAX_CP_LOSS:
                fail(f"band {band}: answer for {cards[e[0]][0]} loses over MAX_CP_LOSS")
            elif e[3] <= e[4]:
                fail(f"band {band}: answer for {cards[e[0]][0]} does not score better")
        switched = sum(len(e) > 2 for e in ranked)
        if ranked and switched / len(ranked) > 0.25:
            fail(f"band {band}: {switched}/{len(ranked)} answers differ from Stockfish")

    # Common mistakes: a legal move that is not an accepted answer, played
    # by enough of the band, losing enough, with a legal reply
    for band, mistakes in data.get("bandMistakes", {}).items():
        choice = {e[0]: e for e in data["bands"][band]}
        for i, (uci, san, pct, reply, cp, mate, best_cp, best_mate) in mistakes.items():
            c, e = cards[int(i)], choice.get(int(i))
            accepted = {c[1]} | ({c[7][e[2] - 1][0]} if e and len(e) == 5 else set())
            board = chess.Board(c[0] + " 0 1")
            move = chess.Move.from_uci(uci)
            if e is None or move not in board.legal_moves or board.san(move) != san or uci in accepted:
                fail(f"band {band}: bad mistake {san} for {c[0]}")
                continue
            if pct < 100 * config.MISTAKE_MIN_SHARE - 0.5 or best_cp - cp < config.MISTAKE_MIN_CP_LOSS:
                fail(f"band {band}: mistake {san} for {c[0]} not common or costly enough ({pct}%, {best_cp - cp} cp)")
            board.push(move)
            try:
                board.parse_san(reply)
            except ValueError:
                fail(f"band {band}: illegal reply {reply} to mistake {san} in {c[0]}")

    # The line shown for a band's card is reachable by that band's own
    # answers: it leads to the card, and every move by the card's side is
    # the band's answer in a position of the same band.
    band_lines = data.get("bandLines", {})
    for band, ranked in data["bands"].items():
        answer = {}
        for e in ranked:
            c = cards[e[0]]
            answer[c[0]] = c[1] if len(e) == 2 else c[7][e[2] - 1][0]
        overrides = band_lines.get(band, {})
        for e in ranked:
            c = cards[e[0]]
            line, last = overrides.get(str(e[0]), (c[5], c[6]))
            side = c[0].split()[1]
            board = chess.Board()
            try:
                for s in line:
                    k = key_of(board)
                    move = board.parse_san(s)
                    if k.split()[1] == side and answer.get(k) != move.uci():
                        fail(f"band {band}: line to {c[0]} plays {s}, not the band's answer")
                        break
                    board.push(move)
                else:
                    if key_of(board) != c[0]:
                        fail(f"band {band}: line {line} does not reach {c[0]}")
                    elif line and board.peek().uci() != last:
                        fail(f"band {band}: last move {last} does not match line to {c[0]}")
            except ValueError:
                fail(f"band {band}: illegal line {line} for {c[0]}")

    # Spot-check answers against the Stockfish cache and a fresh search
    cache = sqlite3.connect(config.STOCKFISH_CACHE)
    engine = chess.engine.SimpleEngine.popen_uci(str(config.STOCKFISH_PATH))
    engine.configure({"Threads": config.STOCKFISH_THREADS, "Hash": 256})
    random.seed(1)
    try:
        for key, best, san, cp, mate, line, last, others, depth, source, _ in random.sample(
            cards, min(SAMPLE_FOR_STOCKFISH, len(cards))
        ):
            table = "cloud_evals" if source == "cloud" else "analyses"
            row = cache.execute(f"SELECT moves FROM {table} WHERE key = ?", (key,)).fetchone()
            if not row or json.loads(row[0])[0][0] != best:
                fail(f"{key}: top move {best} not the cached {source} move")
            board = chess.Board(key + " 0 1")
            limit = chess.engine.Limit(depth=config.STOCKFISH_DEPTH)
            top = engine.analyse(board, limit)["score"].pov(board.turn).score(mate_score=100_000)
            ours = engine.analyse(board, limit, root_moves=[chess.Move.from_uci(best)])
            ours = ours["score"].pov(board.turn).score(mate_score=100_000)
            # Multi-threaded search is not deterministic; the stored move
            # must still be (near-)best on a fresh search.
            if top - ours > 30:
                fail(f"{key}: {san} is {top - ours}cp worse than a fresh best move")
    finally:
        engine.quit()

    sizes = {band: len(r) for band, r in data["bands"].items()}
    print(f"{len(cards):,} unique cards; per band: {min(sizes.values())}–{max(sizes.values())}")
    for f in failures[:50]:
        print("FAIL", f)
    print("ALL DATA TESTS PASSED" if not failures else f"{len(failures)} failures")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
