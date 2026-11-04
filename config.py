"""
Shared configuration for the chess opening flashcard pipeline.
Paths are relative to the repository root so scripts can be run
from any working directory.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"

# ============================================================
# DATA
# ============================================================

PGN_PATH = DATA_DIR / "lichess_db_standard_rated_2026-07.pgn.zst"
DATABASE = DATA_DIR / "opening_stats.db"

# Update this path for your machine
STOCKFISH_PATH = Path("/Users/rc/Downloads/stockfish/stockfish-macos-x86-64-bmi2")

# ============================================================
# DATABASE BUILD
# ============================================================

# None = the whole PGN file (~100M games, ~2.5 h)
MAX_GAMES = 20_000_000
PLIES_TO_PROCESS = 16
# Rare move sequences are pruned this often (bounds memory use)
PRUNE_EVERY_GAMES = 1_000_000

# ============================================================
# WEBSITE EXPORT
# ============================================================

WEB_DIR = ROOT / "web"
WEB_DATA_FILE = WEB_DIR / "data.js"
STOCKFISH_CACHE = DATA_DIR / "stockfish_cache.db"

# Ratings the website accepts. One rating band is exported per 100 points.
MIN_RATING = 400
MAX_RATING = 2500

# Opponents are assumed to be rated from (rating - BELOW) to (rating + ABOVE).
OPPONENT_RATING_BELOW = 100
OPPONENT_RATING_ABOVE = 300

# Largest "number of cards" the website offers per rating.
MAX_CARDS = 2000

# Stop following an opponent position with fewer games than this in the
# rating band (move frequencies would be noise).
MIN_NODE_GAMES = 20

# Evaluations come from the Lichess cloud-eval API (the same data as
# database.lichess.org/#evals, typically depth 25-60) when it has the
# position at STOCKFISH_DEPTH or deeper; otherwise local Stockfish
# analyses it to STOCKFISH_DEPTH (~20 s per position on a 2-core laptop).
# Either way the top STOCKFISH_MULTIPV moves are kept.
# import_lichess_evals.py loads the downloaded file into the cache. The
# API is only a fallback for positions the import did not cover; it rate
# limits heavily (HTTP 429 for hours), so it is off by default.
USE_LICHESS_CLOUD_EVALS = True
LICHESS_EVALS_FILE = DATA_DIR / "lichess_evals" / "lichess_db_eval.jsonl.zst"
# Opening names: lichess-org/chess-openings a.tsv ... e.tsv (CC0)
OPENINGS_DIR = DATA_DIR / "openings"
USE_LICHESS_CLOUD_API = False
LICHESS_CLOUD_EVAL_URL = "https://lichess.org/api/cloud-eval"
STOCKFISH_DEPTH = 22
STOCKFISH_MULTIPV = 3
STOCKFISH_THREADS = 4
STOCKFISH_HASH_MB = 1024

# Your move maximises your expected score at your rating (see
# choose_move in export_web_data.py). Per rating band, two numbers are fitted
# from the data rather than set by hand: how strongly Stockfish's
# evaluation turns into results there, and how large real "practical"
# differences between moves are beyond the evaluation. A move's own
# results are then trusted in proportion to how many games back them.
# Variance of one game's score (win 1, draw 0.5, loss 0); 0.25 is the
# no-draw maximum, which errs toward trusting Stockfish.
SCORE_VARIANCE = 0.25
# Moves need this many games in the band to enter the fit.
FIT_MIN_GAMES = 30
# Guardrail: never pick a move more than this many centipawns below the
# top move, whatever the statistics say.
MAX_CP_LOSS = 50

# Captions: name the band's most played move as a common mistake only when
# at least this share of the band's players choose it, it loses at least
# this many centipawns against the answer (comparing the evaluations of
# the positions after each move), and the position has enough
# games for the share to mean something.
MISTAKE_MIN_SHARE = 0.25
MISTAKE_MIN_CP_LOSS = 80
MISTAKE_MIN_GAMES = 100
