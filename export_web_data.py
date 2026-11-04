#!/usr/bin/env python3
"""
Export web/data.js for the flashcard website.

For every rating band the website supports, walk the opening tree
best-first, assuming:
  * you always play Stockfish's best move, and
  * opponents rated (rating - BELOW)..(rating + ABOVE) reply with the
    move frequencies seen in the database.
Each position where it is your move is a card; cards are ranked by the
probability of reaching them (as White or Black, each half your games).

Your move is the one of Stockfish's top STOCKFISH_MULTIPV moves with the
best predicted score at your rating (fit_band, choose_move): Stockfish's
evaluation, scaled by how much evaluations matter in your band, plus the
part of the move's own results in your band that the evaluation does not
explain, trusted according to how many games back it. The choice can
differ per band.

Card identity is the position (placement, side to move, castling,
en passant), so the same position is the same card at every rating.
Evaluations come from Lichess cloud evals (Stockfish run by Lichess
users, typically depth 25-60; loaded by import_lichess_evals.py, or the
API if enabled) when they have the position at STOCKFISH_DEPTH or
deeper, otherwise from local Stockfish. Both are
cached in data/stockfish_cache.db, so re-runs only fetch or analyse new
positions. Bands are processed round-robin; data.js is
only rewritten when the run finishes, so the site keeps the previous data
while a long run is in progress.
"""

import heapq
import itertools
import json
import math
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict

import chess
import chess.engine

from config import (
    DATABASE,
    LICHESS_CLOUD_EVAL_URL,
    MAX_CARDS,
    MAX_CP_LOSS,
    MAX_RATING,
    MIN_NODE_GAMES,
    MIN_RATING,
    FIT_MIN_GAMES,
    MISTAKE_MIN_CP_LOSS,
    MISTAKE_MIN_GAMES,
    MISTAKE_MIN_SHARE,
    OPPONENT_RATING_ABOVE,
    OPPONENT_RATING_BELOW,
    SCORE_VARIANCE,
    STOCKFISH_CACHE,
    STOCKFISH_DEPTH,
    STOCKFISH_HASH_MB,
    STOCKFISH_MULTIPV,
    STOCKFISH_PATH,
    STOCKFISH_THREADS,
    USE_LICHESS_CLOUD_API,
    USE_LICHESS_CLOUD_EVALS,
    WEB_DATA_FILE,
)
from captions import describe, load_openings, opening_name

PRINT_EVERY_EVALS = 10
# Ignore branches less likely than this; they can never make a deck.
MIN_PROBABILITY = 1e-6

START_KEY = " ".join(chess.STARTING_FEN.split()[:4])


def position_key(fen: str) -> str:
    """FEN without the halfmove clock and fullmove number."""
    return " ".join(fen.split()[:4])


def band_buckets(band: int) -> list[int]:
    """Elo buckets of opponents for any rating in [band, band + 99]."""
    lo = ((band - OPPONENT_RATING_BELOW) // 100) * 100
    hi = ((band + OPPONENT_RATING_ABOVE) // 100) * 100
    return list(range(lo, hi + 1, 100))


BANDS = list(range((MIN_RATING // 100) * 100, MAX_RATING + 1, 100))


# ============================================================
# DATABASE: opponent move frequencies
# ============================================================


class MoveStats:
    """
    Per move and Elo bucket of the mover's opponent: (games, half-points
    scored by the mover, half-points the ratings predicted for the mover),
    with an LRU cache.
    """

    def __init__(self, path):
        self.conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        self.cache: OrderedDict[str, dict[str, dict[int, tuple]]] = OrderedDict()

    def get(self, key: str) -> dict[str, dict[int, tuple[int, int, float]]]:
        if key in self.cache:
            self.cache.move_to_end(key)
            return self.cache[key]
        moves: dict[str, dict[int, tuple[int, int, float]]] = {}
        # Range scan on the primary-key index: every FEN of this key
        rows = self.conn.execute(
            "SELECT move, opponent_elo_bucket, count, mover_half_points, "
            "mover_expected_half_points FROM moves WHERE fen >= ? AND fen < ?",
            (key + " ", key + " ~"),
        )
        for uci, bucket, count, half_points, expected in rows:
            per_bucket = moves.setdefault(uci, {})
            games, points, exp = per_bucket.get(bucket, (0, 0, 0.0))
            per_bucket[bucket] = (games + count, points + half_points, exp + expected)
        self.cache[key] = moves
        if len(self.cache) > 200_000:
            self.cache.popitem(last=False)
        return moves

    def in_band(self, key: str, buckets: list[int]) -> dict[str, tuple[int, int, float]]:
        """uci -> (games, mover half-points, expected half-points) summed over the band's buckets"""
        totals = {}
        for uci, per_bucket in self.get(key).items():
            games = points = expected = 0
            for b in buckets:
                g, p, e = per_bucket.get(b, (0, 0, 0.0))
                games += g
                points += p
                expected += e
            totals[uci] = (games, points, expected)
        return totals


# ============================================================
# STOCKFISH (Lichess cloud or local) with persistent cache
# ============================================================


class Evaluator:
    def __init__(self):
        self.db = sqlite3.connect(STOCKFISH_CACHE)
        # moves: JSON [[uci, centipawns, mate or null], ...], best first.
        # (The older single-move "evals" table is no longer used.)
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS analyses (
                key TEXT PRIMARY KEY,
                depth INTEGER NOT NULL,
                multipv INTEGER NOT NULL,
                moves TEXT NOT NULL
            )
        """)
        # Lichess cloud evals in the same move format; moves NULL = not found
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS cloud_evals (
                key TEXT PRIMARY KEY,
                depth INTEGER,
                moves TEXT
            )
        """)
        self.engine = None
        self.new_evals = 0
        self.cloud_hits = 0
        self.local_evals = 0
        # Seconds between cloud requests; grows on 429 (rate limit), then
        # creeps back down
        self.cloud_delay = 1.0
        self.last_request = 0.0

    def _engine(self):
        if self.engine is None:
            self.engine = chess.engine.SimpleEngine.popen_uci(str(STOCKFISH_PATH))
            self.engine.configure(
                {"Threads": STOCKFISH_THREADS, "Hash": STOCKFISH_HASH_MB}
            )
        return self.engine

    def candidates(self, key: str) -> tuple[list[tuple[str, int, int | None]], int, str]:
        """
        Stockfish's top moves, best first, the search depth and the source
        ("cloud" or "local"):
        [(uci, centipawns for side to move, mate-in or None), ...]
        """
        if USE_LICHESS_CLOUD_EVALS:
            cloud = self._cloud(key)
            if cloud and cloud[0] >= STOCKFISH_DEPTH:
                self.cloud_hits += 1
                return cloud[1][:STOCKFISH_MULTIPV], cloud[0], "cloud"
        self.local_evals += 1
        return self._local(key), STOCKFISH_DEPTH, "local"

    def cached(self, key: str):
        """Best-first [(uci, centipawns, mate), ...] from the cache only, or None."""
        for table in ("cloud_evals", "analyses"):
            row = self.db.execute(f"SELECT moves FROM {table} WHERE key = ?", (key,)).fetchone()
            if row and row[0]:
                return [tuple(m) for m in json.loads(row[0])]
        return None

    def all_cached(self):
        """(key, best-first moves) for every cached position, cloud first."""
        seen = set()
        for table in ("cloud_evals", "analyses"):
            for key, moves in self.db.execute(f"SELECT key, moves FROM {table}").fetchall():
                if moves and key not in seen:
                    seen.add(key)
                    yield key, [tuple(m) for m in json.loads(moves)][:STOCKFISH_MULTIPV]

    def _cloud(self, key: str):
        """(depth, moves) from the Lichess cloud, or None if it lacks the position."""
        row = self.db.execute(
            "SELECT depth, moves FROM cloud_evals WHERE key = ?", (key,)
        ).fetchone()
        if row:
            return (row[0], [tuple(m) for m in json.loads(row[1])]) if row[1] else None
        if not USE_LICHESS_CLOUD_API:
            return None

        url = LICHESS_CLOUD_EVAL_URL + "?" + urllib.parse.urlencode(
            {"fen": key + " 0 1", "multiPv": STOCKFISH_MULTIPV}
        )
        request = urllib.request.Request(url, headers={"User-Agent": "chess-opening-trainer"})
        failures = 0
        while True:
            time.sleep(max(0.0, self.last_request + self.cloud_delay - time.time()))
            self.last_request = time.time()
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    data = json.load(response)
                self.cloud_delay = max(1.0, self.cloud_delay * 0.97)
                break
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    data = None
                    break
                if e.code == 429:
                    # Lichess asks clients to wait a minute; then go slower
                    self.cloud_delay = min(20.0, self.cloud_delay * 1.5)
                    time.sleep(60)
                    continue
                failures += 1
            except (urllib.error.URLError, TimeoutError):
                failures += 1
            if failures >= 5:
                return None  # network trouble: use local Stockfish, retry next run
            time.sleep(5 * failures)

        result = None
        if data:
            board = chess.Board(key + " 0 1")
            sign = 1 if board.turn == chess.WHITE else -1  # cloud scores are White's view
            moves = []
            for pv in data["pvs"]:
                # Castling comes as king-takes-rook (e1h1); parse_uci normalises it
                uci = board.parse_uci(pv["moves"].split()[0]).uci()
                if "mate" in pv:
                    mate = sign * pv["mate"]
                    cp = 100_000 - mate if mate > 0 else -100_000 - mate
                else:
                    mate, cp = None, sign * pv["cp"]
                moves.append((uci, cp, mate))
            moves.sort(key=lambda m: -m[1])
            result = (data["depth"], moves)
        self.db.execute(
            "INSERT OR REPLACE INTO cloud_evals VALUES (?, ?, ?)",
            (key, result[0] if result else None, json.dumps(result[1]) if result else None),
        )
        self.db.commit()
        self.new_evals += 1
        return result

    def _local(self, key: str) -> list[tuple[str, int, int | None]]:
        row = self.db.execute(
            "SELECT moves FROM analyses WHERE key = ? AND depth >= ? AND multipv >= ?",
            (key, STOCKFISH_DEPTH, STOCKFISH_MULTIPV),
        ).fetchone()
        if row:
            return [tuple(m) for m in json.loads(row[0])][:STOCKFISH_MULTIPV]

        board = chess.Board(key + " 0 1")
        infos = self._engine().analyse(
            board,
            chess.engine.Limit(depth=STOCKFISH_DEPTH),
            multipv=STOCKFISH_MULTIPV,
            game=key,  # new game per position: no stale search state
        )
        moves = []
        for info in infos:
            if "pv" not in info:
                continue
            score = info["score"].pov(board.turn)
            moves.append((info["pv"][0].uci(), score.score(mate_score=100_000), score.mate()))
        moves.sort(key=lambda m: -m[1])
        self.db.execute(
            "INSERT OR REPLACE INTO analyses VALUES (?, ?, ?, ?)",
            (key, STOCKFISH_DEPTH, STOCKFISH_MULTIPV, json.dumps(moves)),
        )
        self.db.commit()
        self.new_evals += 1
        return moves

    def close(self):
        if self.engine:
            self.engine.quit()


# ============================================================
# MOVE CHOICE: Stockfish with a small win-rate bias
# ============================================================


def expected_score(cp: int) -> float:
    """Stockfish centipawns -> expected score (Lichess win% model)."""
    return 1 / (1 + math.exp(-0.00368208 * max(-2000, min(2000, cp))))


def excess(stats: tuple[int, int, float]) -> float:
    """
    Score per game above what the players' ratings predict (Elo). Raw
    scores flatter moves that stronger players prefer, since those
    players win more anyway.
    """
    games, half_points, expected = stats
    return (half_points - expected) / 2 / games


def switch_gain(top, alt, top_stats, alt_stats, fit) -> float:
    """
    Predicted extra score per game from playing alt instead of Stockfish's
    top move. Model: a move's result in the band = slope * Stockfish
    expected score + a practical effect drawn from N(0, tau2); a move's
    measured excess is that plus sampling noise SCORE_VARIANCE / games.
    The gain is the posterior mean of the difference: the evaluation's
    part, plus the unexplained part of the measured difference, shrunk by
    how much of its variance is real rather than noise.
    """
    slope, tau2 = fit
    d_eval = expected_score(alt[1]) - expected_score(top[1])
    if not top_stats[0] or not alt_stats[0]:
        return slope * d_eval
    noise = SCORE_VARIANCE * (1 / top_stats[0] + 1 / alt_stats[0])
    unexplained = excess(alt_stats) - excess(top_stats) - slope * d_eval
    return slope * d_eval + 2 * tau2 / (2 * tau2 + noise) * unexplained


def fit_band(band: int, stats: "MoveStats", evaluator: "Evaluator") -> tuple[float, float]:
    """
    (slope, tau2) for switch_gain, fitted on every evaluated position:
    one sample per (top move, alternative) pair both played at least
    FIT_MIN_GAMES times in the band. Weighted least squares for the
    slope, method of moments for tau2, alternated until they settle.
    """
    buckets = band_buckets(band)
    pairs = []  # (eval difference, measured difference, sampling variance)
    for key, candidates in evaluator.all_cached():
        if len(candidates) < 2:
            continue
        band_stats = stats.in_band(key, buckets)
        top_stats = band_stats.get(candidates[0][0])
        if not top_stats or top_stats[0] < FIT_MIN_GAMES:
            continue
        for alt in candidates[1:]:
            alt_stats = band_stats.get(alt[0])
            if not alt_stats or alt_stats[0] < FIT_MIN_GAMES or candidates[0][1] - alt[1] > MAX_CP_LOSS:
                continue
            pairs.append((
                expected_score(alt[1]) - expected_score(candidates[0][1]),
                excess(alt_stats) - excess(top_stats),
                SCORE_VARIANCE * (1 / top_stats[0] + 1 / alt_stats[0]),
            ))
    if len(pairs) < 50:
        return 1.0, 0.0  # too little data: follow Stockfish
    slope, tau2 = 1.0, 0.0
    for _ in range(50):
        weights = [1 / (2 * tau2 + v) for _, _, v in pairs]
        slope = sum(w * de * dm for w, (de, dm, _) in zip(weights, pairs)) / sum(
            w * de * de for w, (de, _, _) in zip(weights, pairs)
        )
        slope = max(0.0, slope)
        excess_var = sum(
            w * ((dm - slope * de) ** 2 - v) for w, (de, dm, v) in zip(weights, pairs)
        ) / sum(weights)
        tau2 = max(0.0, excess_var / 2)
    return slope, tau2


def choose_move(candidates, band_stats, fit) -> tuple[int, list[float]]:
    """
    Index into candidates of the move with the best predicted score in
    this band, and each candidate's predicted score for the side to move
    (the top move's rating-adjusted score, plus switch_gain for the
    others) for the caption.
    """
    total_games = sum(g for g, _, _ in band_stats.values())
    total_points = sum(p for _, p, _ in band_stats.values())
    mean = total_points / 2 / total_games if total_games else 0.5
    top_stats = band_stats.get(candidates[0][0], (0, 0, 0.0))
    total_excess = (total_points - sum(e for _, _, e in band_stats.values())) / 2
    # Top move's score: the position's average, corrected by how much
    # better or worse than average its players do for their ratings
    top_score = mean + (excess(top_stats) - total_excess / total_games if top_stats[0] else 0.0)
    gains = [0.0] + [
        switch_gain(candidates[0], alt, top_stats, band_stats.get(alt[0], (0, 0, 0.0)), fit)
        for alt in candidates[1:]
    ]
    scores = [top_score + g for g in gains]

    best_cp, best_mate = candidates[0][1], candidates[0][2]
    if best_mate is not None and best_mate > 0:
        return 0, scores  # never trade a forced mate for statistics
    chosen = 0
    for i, (uci, cp, mate) in enumerate(candidates[1:], 1):
        if best_cp - cp <= MAX_CP_LOSS and gains[i] > gains[chosen]:
            chosen = i
    return chosen, scores


def after_move(evaluator, key: str, uci: str):
    """(position after uci, its best reply, mover's centipawns, mover's mate) from the cache, or None."""
    child = play(key, uci)[1]
    replies = evaluator.cached(child)
    if not replies:
        return None
    reply, cp, mate = replies[0]
    return child, reply, -cp, (-mate if mate is not None else None)  # back to the mover's view


def common_mistake(key, answer, accepted, band_stats, evaluator):
    """
    The band's most played move when it is a clear mistake:
    (uci, SAN, % of the band's players, punishing reply SAN, mover's
    centipawns and mate after it, the same after the answer), else None.
    Both sides of the comparison use the evaluations of the positions after
    the move (cached only), so they come from the same kind of search.
    """
    total = sum(g for g, _, _ in band_stats.values())
    if total < MISTAKE_MIN_GAMES:
        return None
    uci, (games, *_) = max(band_stats.items(), key=lambda kv: kv[1][0])
    if games / total < MISTAKE_MIN_SHARE or uci in accepted:
        return None
    wrong, right = after_move(evaluator, key, uci), after_move(evaluator, key, answer)
    if not wrong or not right or right[2] - wrong[2] < MISTAKE_MIN_CP_LOSS:
        return None
    child, reply, cp, mate = wrong
    try:
        reply_san = play(child, reply)[0]
    except (ValueError, AssertionError):
        return None
    return uci, play(key, uci)[0], round(100 * games / total), reply_san, cp, mate, right[2], right[3]


# ============================================================
# TREE WALK
# ============================================================

_child_cache: dict[tuple[str, str], tuple[str, str]] = {}


def play(key: str, uci: str) -> tuple[str, str]:
    """(SAN of uci in key, key after the move)"""
    cached = _child_cache.get((key, uci))
    if cached:
        return cached
    board = chess.Board(key + " 0 1")
    move = chess.Move.from_uci(uci)
    san = board.san(move)
    board.push(move)
    result = (san, position_key(board.fen()))
    _child_cache[(key, uci)] = result
    return result


def walk_band(band: int, stats: MoveStats, evaluator: Evaluator, cards: dict, openings: dict, fit):
    """
    Generator yielding (card_key, probability, choice, path, mistake) for one rating
    band in decreasing probability; choice is None when the answer is
    Stockfish's top move, else (index into the card's candidates, its
    human score, the top move's human score). path is the band's own
    ((san, uci), ...) from the start; mistake is common_mistake(). Fills `cards` with
    per-position data the first time each card is found.
    """
    buckets = band_buckets(band)
    tiebreak = itertools.count()
    # (−probability, tiebreak, key, user colour, path of (san, uci))
    heap = [
        (-0.5, next(tiebreak), START_KEY, chess.WHITE, ()),
        (-0.5, next(tiebreak), START_KEY, chess.BLACK, ()),
    ]
    visited: set[tuple[str, bool]] = set()

    while heap:
        neg_p, _, key, colour, path = heapq.heappop(heap)
        if (key, colour) in visited:
            continue  # transposition already reached by a likelier path
        visited.add((key, colour))
        p = -neg_p
        turn = key.split()[1] == "w"

        if turn == colour:
            # Your move: a card. Continue with the chosen move.
            candidates, depth, source = evaluator.candidates(key)
            band_stats = stats.in_band(key, buckets)
            index, scores = choose_move(candidates, band_stats, fit)
            if key not in cards:
                board = chess.Board(key + " 0 1")
                line = [s for s, _ in path]
                # Square the opponent just captured on, if they did
                took = (chess.Move.from_uci(path[-1][1]).to_square
                        if path and "x" in path[-1][0] else None)
                cards[key] = {
                    # Per candidate: (opening name, what the move does)
                    "notes": [
                        (
                            opening_name(openings, line, play(key, uci)[0]),
                            describe(board, chess.Move.from_uci(uci), took),
                        )
                        for uci, _, _ in candidates
                    ],
                    "candidates": [
                        (uci, play(key, uci)[0], cp, mate) for uci, cp, mate in candidates
                    ],
                    "line": [s for s, _ in path],
                    "last": path[-1][1] if path else None,
                    "depth": depth,
                    "source": source,
                }
            uci = candidates[index][0]
            san, child = play(key, uci)
            choice = None if index == 0 else (index, scores[index], scores[0])
            accepted = {candidates[0][0], candidates[index][0]}
            mistake = common_mistake(key, candidates[index][0], accepted, band_stats, evaluator)
            yield key, p, choice, path, mistake
            heapq.heappush(
                heap, (neg_p, next(tiebreak), child, colour, path + ((san, uci),))
            )
        else:
            # Opponent's move: branch by frequency in this band.
            counts = {uci: games for uci, (games, *_) in stats.in_band(key, buckets).items()}
            total = sum(counts.values())
            if total < MIN_NODE_GAMES:
                continue
            for uci, count in counts.items():
                child_p = p * count / total
                if count == 0 or child_p < MIN_PROBABILITY:
                    continue
                san, child = play(key, uci)
                heapq.heappush(
                    heap,
                    (-child_p, next(tiebreak), child, colour, path + ((san, uci),)),
                )


# ============================================================
# OUTPUT
# ============================================================


def band_entry(index: int, p: float, choice) -> list:
    entry = [index, float(f"{p:.4g}")]
    if choice:
        i, score, top_score = choice
        entry += [i, round(score * 1000) / 10, round(top_score * 1000) / 10]
    return entry


def write_data(cards: dict, rankings: dict[int, list], fits: dict) -> None:
    used = {key for ranked in rankings.values() for key, *_ in ranked}
    keys = sorted(used)
    index = {key: i for i, key in enumerate(keys)}
    names = sorted({name for k in keys for name, _ in cards[k]["notes"] if name})
    name_index = {name: i for i, name in enumerate(names)}

    data = {
        "generated": time.strftime("%Y-%m-%d %H:%M"),
        "stockfishDepth": STOCKFISH_DEPTH,
        # band -> [slope, tau2] from fit_band
        "bandFits": {str(band): [round(x, 5) for x in fit] for band, fit in fits.items()},
        "minRating": MIN_RATING,
        "maxRating": MAX_RATING,
        "opponentBelow": OPPONENT_RATING_BELOW,
        "opponentAbove": OPPONENT_RATING_ABOVE,
        "maxCards": MAX_CARDS,
        # [key, Stockfish top uci, SAN, centipawns, mate, line SANs,
        #  last move uci, other candidates [[uci, SAN, centipawns, mate], ...],
        #  search depth, "cloud" (Lichess) or "local",
        #  notes per candidate (top first) [[opening name index or -1,
        #  what the move does], ...]]
        "cards": [
            [
                k,
                *cards[k]["candidates"][0],
                cards[k]["line"],
                cards[k]["last"],
                [list(c) for c in cards[k]["candidates"][1:]],
                cards[k]["depth"],
                cards[k]["source"],
                [[name_index.get(name, -1), what] for name, what in cards[k]["notes"]],
            ]
            for k in keys
        ],
        # band -> [[card index, probability], ...] in rank order. When the
        # band's answer is not Stockfish's top move the entry continues
        # [..., candidate index (1 = first "other"), answer's score %,
        # top move's score %] (scores of players in the band).
        "bands": {
            str(band): [band_entry(index[k], p, choice) for k, p, choice, *_ in ranked]
            for band, ranked in rankings.items()
        },
        # band -> {card index: [line SANs, last move uci]} where the band's
        # own answers reach the card by a different line than the card's
        # (another band's answers or a transposition)
        "bandLines": {
            str(band): {
                index[k]: [[san for san, _ in path], path[-1][1] if path else None]
                for k, _, _, path, _ in ranked
                if [san for san, _ in path] != cards[k]["line"]
            }
            for band, ranked in rankings.items()
        },
        # Caption opening names, referenced by index from card notes
        "openings": names,
        # band -> {card index: [uci, SAN, % of the band's players, reply SAN,
        #  mover centipawns, mover mate, the same after the answer]}: the
        #  band's most played move where it is a clear mistake
        "bandMistakes": {
            str(band): {index[k]: list(mistake) for k, _, _, _, mistake in ranked if mistake}
            for band, ranked in rankings.items()
        },
    }

    WEB_DATA_FILE.parent.mkdir(exist_ok=True)
    tmp = WEB_DATA_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("// Generated by export_web_data.py. Do not edit.\n")
        f.write("window.OPENING_DATA = ")
        json.dump(data, f, separators=(",", ":"))
        f.write(";\n")
    tmp.replace(WEB_DATA_FILE)


def main() -> None:
    print(f"Rating bands: {BANDS[0]}–{BANDS[-1]} ({len(BANDS)})")
    print(
        f"Cards per band: {MAX_CARDS:,} | Stockfish depth {STOCKFISH_DEPTH}, "
        f"top {STOCKFISH_MULTIPV} moves"
    )

    stats = MoveStats(DATABASE)
    evaluator = Evaluator()
    cards: dict = {}
    rankings: dict[int, list] = {band: [] for band in BANDS}
    openings = load_openings()
    fits = {}
    for band in BANDS:
        fits[band] = fit_band(band, stats, evaluator)
        slope, tau2 = fits[band]
        print(f"  {band}: evaluation slope {slope:.2f}, practical effects sd {math.sqrt(tau2) * 100:.1f}%", flush=True)
    walkers = {band: walk_band(band, stats, evaluator, cards, openings, fits[band]) for band in BANDS}
    start = time.time()
    last_print = 0

    try:
        # Round-robin so every band gets its top cards first
        while walkers:
            for band in list(walkers):
                try:
                    rankings[band].append(next(walkers[band]))
                except StopIteration:
                    del walkers[band]
                    continue
                if len(rankings[band]) >= MAX_CARDS:
                    del walkers[band]

            if evaluator.new_evals - last_print >= PRINT_EVERY_EVALS:
                last_print = evaluator.new_evals
                done = min(len(r) for r in rankings.values())
                elapsed = time.time() - start
                print(
                    f"  every band has ≥{done:,} cards | {len(cards):,} unique | "
                    f"{evaluator.new_evals:,} new evals | "
                    f"{evaluator.cloud_hits:,} cloud / {evaluator.local_evals:,} local | "
                    f"cloud delay {evaluator.cloud_delay:.1f} s | "
                    f"{elapsed / max(1, evaluator.new_evals):.1f} s/eval | "
                    f"{elapsed / 3600:.1f} h",
                    flush=True,
                )
    finally:
        evaluator.close()

    # Only a finished run replaces the site's data
    write_data(cards, rankings, fits)

    entries = [e for ranked in rankings.values() for e in ranked]
    switched = sum(1 for _, _, choice, *_ in entries if choice)
    mistakes = sum(1 for *_, mistake in entries if mistake)
    print()
    print(f"Unique cards: {len(cards):,}")
    print(
        f"Answer is not Stockfish's top move in {switched:,} of {len(entries):,} "
        f"band cards ({100 * switched / max(1, len(entries)):.1f}%)"
    )
    print(f"Common mistake shown in {mistakes:,} band cards ({100 * mistakes / max(1, len(entries)):.1f}%)")
    for band in BANDS:
        print(f"  {band}: {len(rankings[band]):,} cards")
    print(f"Wrote {WEB_DATA_FILE}")


if __name__ == "__main__":
    main()
