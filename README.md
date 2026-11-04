# Chess Opening Trainer

A spaced-repetition website for learning opening theory. Enter your rating
and how many cards you want; the site picks the positions you are most likely
to face and quizzes you on Stockfish's best move (with a small bias toward
moves that score well at your rating), scheduling reviews like Anki.

Open `web/index.html` in a browser. No server or install is needed.

## How cards are chosen

- **You play the move with the best predicted score at your rating**,
  chosen from Stockfish's top 3 (depth 22 or deeper; from the Lichess
  cloud evaluation database where available, otherwise local Stockfish).
  For each rating band the export fits two numbers from the data: how
  strongly Stockfish's evaluation turns into results at that level, and
  how large real practical differences between moves are beyond the
  evaluation. A move's own results count only as far as the number of
  games behind them makes them trustworthy (empirical Bayes), and are
  measured against what the players' ratings predict, because raw win
  rates flatter moves that stronger players prefer. So Stockfish's top
  move stays the answer unless an alternative within 0.5 pawns has
  clearly, reliably better results at your rating. Each card has exactly
  one correct move, and every later card follows it; when the statistics
  picked it, the caption says so. The answer can differ between ratings.
  Cards are positions reachable when you play these moves.
- **Opponents are rated from your rating −100 to +300.** Their replies are
  weighted by how often players in that range chose each move (Lichess games).
- Cards are ranked by the probability of reaching them (half your games as
  White, half as Black). "Number of cards" takes the top N.
- **A card is a board position** (pieces, side to move, castling, en passant).
  The same position is the same card at every rating, so what you learned at
  one rating carries over when your rating changes.

## Studying

- Every page load asks for your rating. The session then shows reviews that
  are due, plus new cards from your rating's deck, up to the
  new-cards-per-day limit. Reviews cover every position you have studied,
  at any rating, that your rating's answers can reach. Positions only
  reachable at other ratings keep their progress for when you return.
- Play the move on the board (drag or click). A correct move offers
  Again / Hard / Good / Easy; a wrong move or "Show answer" counts as Again.
  Keys: 1–4, Space = Good (or continue), Enter = show answer.
- Scheduling is Anki's SM-2: learning steps 1m and 10m, graduating interval
  1 day, easy interval 4 days, starting ease 250%, day rollover at 4 am.
- The strip under the header shows, for each of your move numbers, the
  share of games at your rating (weighted by how often each position
  comes up) in which you have played only cards you got right last
  time, plus the average number of such moves.
- After you answer, one line helps you remember the move: the opening's
  name, what the move does (develops, takes the centre, pins, ...), and,
  only where 25% or more of players at your rating get it wrong at a cost
  of 0.8 pawns or more, that common mistake and how it is punished.
- Progress is stored in the browser (localStorage) for this page. Use
  **Back up** / **Restore** to keep a copy or move to another browser.


## Best Move tab

The second tab trains the skill openings alone don't: picking a good move in
a position you have never seen, from where your opening prep ends (the
leaves of your rating's deck) through middlegames to king-and-pawn endings.

- **Positions** come from (a) real Lichess games of your level that went
  through those leaves and (b) Stockfish-vs-Stockfish games at your level
  (`UCI_Elo`, approximate). Each is labelled with Stockfish's top 12 moves
  (depth 14). The pool is rating independent: your rating is applied when
  you answer. A position is never asked twice.
- **Good enough** depends on rating: a move counts if its rank is within
  n(rating) and it costs at most cap(rating) points of win chance. Both are
  fitted from real games by `bm/calibrate.py` (a player restricted to those
  moves loses no more per move than real players of that rating, so beats
  them on average) and interpolated, so any rating works and changing it
  at any time is safe.
- **Themes** (fork, pin, passed pawn, back rank, rook endgame, defending, ...)
  are tagged by rule (`bm/themes.py`). Practice is steered by Thompson
  sampling: themes where you fall furthest below what typical players at your
  rating manage are drawn more; untried themes are explored too. After a
  mistake the next position shares its themes but is a different board.
- Progress is stored under its own key (`openingTrainer.best.v1`), separate
  from the opening cards. Back up / Restore include both.

```
python3 -m bm.leaves      # where each band's prep ends -> data/best_leaves.json
python3 -m bm.sample      # Lichess games through those leaves (~25 min)
python3 -m bm.generate    # endless: more positions + simulated games, labelled
python3 -m bm.calibrate   # fit n(rating), cap(rating), theme baselines
python3 -m bm.export      # write web/puzzles/ (static shards + manifest)
python3 serve.py --generate   # http://localhost:8765, new positions stream in
python3 tests/test_best.py
```

Opening the page from `web/index.html` or GitHub Pages uses the exported
shards only. `serve.py` adds positions generated since the last export.
Browsers keep progress per address, so use Back up / Restore once when you
move between `file://`, `localhost:8765` and the Pages URL.

## Rebuilding the data

```
config.py             settings: data paths, sample size, ratings, Stockfish
build_database.py     Lichess PGN (.zst) -> data/opening_stats.db
import_lichess_evals.py  Lichess cloud evals (.jsonl.zst) -> eval cache
export_web_data.py    database + evals/Stockfish -> web/data.js
captions.py           opening names (data/openings/*.tsv) and move descriptions
inspect_database.py   optional: print database statistics
web/                  the website (index.html, app.js, srs.js, data.js, ...)
tests/                test_srs.js, test_web.py, test_data.py
```

```sh
pip install -r requirements.txt
# put a Lichess monthly dump in data/ and set STOCKFISH_PATH in config.py
python3 build_database.py     # ~30 min for 20M games
# optional, saves most local analysis (22 GB download, ~40 min import):
curl -L -C - -o data/lichess_evals/lichess_db_eval.jsonl.zst \
    https://database.lichess.org/lichess_db_eval.jsonl.zst
python3 import_lichess_evals.py
python3 export_web_data.py    # local Stockfish only for positions not imported
node tests/test_srs.js && python3 tests/test_data.py && python3 tests/test_web.py
```

`export_web_data.py` only replaces `web/data.js` when it finishes, so the site
keeps the previous data during a long run. Re-runs reuse
`data/stockfish_cache.db` and only analyse new positions. Progress in the
browser is keyed by position, so it survives every data update.

## Credits

Piece artwork by Colin M.L. Burnett (CC BY-SA 3.0), via python-chess.
Move logic by [chess.js](https://github.com/jhlywa/chess.js) (BSD-2).
Opening names from [lichess-org/chess-openings](https://github.com/lichess-org/chess-openings) (CC0).
Game data and cloud evaluations from the
[Lichess open database](https://database.lichess.org/) (CC0).
