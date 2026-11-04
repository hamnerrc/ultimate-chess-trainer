#!/usr/bin/env python3
"""
Human source: positions from real Lichess games that went through a leaf
of their rating band's opening deck (where opening prep ends).

Pass 1 streams the PGN, matches the first plies against the band's leaf
lines (plain SAN prefix, like build_database.py) and keeps a uniform
reservoir of games per band. Pass 2 replays kept games and stores one
random position after the leaf (middlegame through endgame) for each,
with the move the player actually chose. Candidates go into
data/best_pool.db (key is unique, so reruns only add new positions).

Bullet games are skipped (premoves make them noisy). A game belongs to
the band of its mean rating when the two players are within 200 points.

Usage: python3 -m bm.sample [--games N] [--per-band K] [--seed S]
"""

import argparse
import json
import random
import time

import chess
import zstandard as zstd

import config
from bm.common import BANDS, LEAVES_JSON, SRC_HUMAN, connect_pool, key_of

GAME_SEPARATOR = b"\n\n[Event "
READ_SIZE = 64 << 20
RESULTS = {"1-0", "0-1", "1/2-1/2", "*"}
MAX_LEAF_PLIES = 40


def norm(san: str) -> str:
    return san.rstrip("?!+#")


def header_elo(game: bytes, tag: bytes):
    i = game.find(tag)
    if i < 0:
        return None
    i += len(tag)
    try:
        return int(game[i : game.index(b'"', i)])
    except ValueError:
        return None


def tokens_of(game: bytes, max_bytes=None):
    headers_end = game.find(b"\n\n")
    if headers_end < 0:
        return []
    text = game[headers_end + 2 :]
    if max_bytes:
        text = text[:max_bytes]
    text = text.decode("utf-8", "ignore")
    text = " ".join(part.split("{", 1)[0] for part in text.split("}"))
    out = []
    for token in text.split():
        if "." in token:
            token = token.rpartition(".")[2]
            if not token:
                continue
        if token in RESULTS:
            break
        if token[0] == "$":
            continue
        out.append(norm(token))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--games", type=int, default=8_000_000)
    ap.add_argument("--per-band", type=int, default=600, help="reservoir size (games) per band")
    ap.add_argument("--seed", type=int, default=None)
    args = ap.parse_args()
    rng = random.Random(args.seed)

    leaves = json.loads(LEAVES_JSON.read_text())
    # sequence -> {band: leaf length}
    by_seq: dict[str, set[int]] = {}
    for band, ls in leaves.items():
        for leaf in ls:
            by_seq.setdefault(" ".join(norm(s) for s in leaf["line"]), set()).add(int(band))
    lens = sorted({s.count(" ") + 1 for s in by_seq})
    print(f"{len(by_seq)} distinct leaf lines, lengths {lens[0]}..{lens[-1]}", flush=True)
    max_len = lens[-1]

    reservoirs = {b: [] for b in BANDS}
    seen = {b: 0 for b in BANDS}
    processed = 0
    start = time.time()
    dctx = zstd.ZstdDecompressor()
    done = False
    with open(config.PGN_PATH, "rb") as f, dctx.stream_reader(f, read_size=1 << 22) as reader:
        pending = b""
        while not done:
            chunk = reader.read(READ_SIZE)
            games = (pending + chunk).split(GAME_SEPARATOR)
            pending = games.pop() if chunk else b""
            for game in games:
                processed += 1
                if processed % 500_000 == 0:
                    print(f"{processed:,} games, {sum(seen.values()):,} matched, "
                          f"{processed / (time.time() - start):,.0f}/s", flush=True)
                if processed >= args.games:
                    done = True
                    break
                head = game[:60]
                if b"Bullet" in head:
                    continue
                w = header_elo(game, b'[WhiteElo "')
                b = header_elo(game, b'[BlackElo "')
                if w is None or b is None or abs(w - b) > 200:
                    continue
                band = ((w + b) // 2 // 100) * 100
                if band not in seen:
                    continue
                toks = tokens_of(game, 130 * max_len)
                seq = ""
                leaf_ply = 0
                for i, t in enumerate(toks[:max_len]):
                    seq = f"{seq} {t}" if seq else t
                    bands = by_seq.get(seq)
                    if bands and band in bands:
                        leaf_ply = i + 1  # deepest matching leaf wins
                if not leaf_ply:
                    continue
                seen[band] += 1
                res = reservoirs[band]
                if len(res) < args.per_band:
                    res.append((game, leaf_ply))
                else:
                    j = rng.randrange(seen[band])
                    if j < args.per_band:
                        res[j] = (game, leaf_ply)
            if not chunk:
                done = True
    print("matched per band:", {b: seen[b] for b in BANDS}, flush=True)

    conn = connect_pool()
    added = 0
    for band, res in reservoirs.items():
        for game, leaf_ply in res:
            toks = tokens_of(game)
            if len(toks) < leaf_ply + 8:
                continue
            board = chess.Board()
            moves = []
            try:
                for t in toks:
                    m = board.parse_san(t)
                    moves.append(m)
                    board.push(m)
            except ValueError:
                continue
            conn.execute(
                "INSERT INTO games(band, leaf_ply, moves) VALUES (?,?,?)",
                (band, leaf_ply, " ".join(m.uci() for m in moves)),
            )
            # Position before move number p (0-based ply), after the leaf
            p = rng.randrange(leaf_ply, len(moves) - 1)
            board = chess.Board()
            for m in moves[:p]:
                board.push(m)
            if board.legal_moves.count() < 3:
                continue
            cur = conn.execute(
                "INSERT OR IGNORE INTO candidates(key, band, source, ply, played) VALUES (?,?,?,?,?)",
                (key_of(board), band, SRC_HUMAN, p, moves[p].uci()),
            )
            added += cur.rowcount
        conn.commit()
    print(f"Added {added} human candidates", flush=True)


if __name__ == "__main__":
    main()
