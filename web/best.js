// Best Move tab: pick a good move in fresh middlegame/endgame positions.
// Never repeats a position. Progress lives under its own localStorage key
// ("openingTrainer.best.v1"); the opening trainer's key is never touched.
(function () {
  "use strict";

  const STORAGE_KEY = "openingTrainer.best.v1";
  const MANIFEST = window.BEST_MANIFEST || null;
  const FILES = "abcdefgh";
  const $ = (id) => document.getElementById(id);

  // ------------------------------------------------------------
  // Strictness: what counts as "good enough" at a rating
  // ------------------------------------------------------------

  // Fallback if the data has no calibration: the rule of thumb (rank
  // allowed) with a win-chance cap, interpolated by rating.
  const DEFAULT_CALIB = {
    bands: [500, 1000, 1500, 2000, 2500],
    n: [15, 12, 7, 4, 3],
    cap: [25, 15, 9, 5, 3],
    tie: 0.5,
    baseline: {},
  };
  const CALIB = (MANIFEST && MANIFEST.calibration) || DEFAULT_CALIB;
  const TIE = CALIB.tie ?? 0.5;
  const THEMES = (MANIFEST && MANIFEST.themes) || [];

  function interp(xs, ys, x) {
    if (x <= xs[0]) return ys[0];
    if (x >= xs[xs.length - 1]) return ys[ys.length - 1];
    let i = 0;
    while (xs[i + 1] < x) i++;
    const t = (x - xs[i]) / (xs[i + 1] - xs[i]);
    return ys[i] + t * (ys[i + 1] - ys[i]);
  }

  function ratingToBandIdx(rating) {
    // Map rating to band index (bands are 400, 500, ..., 2500)
    const band = Math.round((rating - 400) / 100);
    return Math.max(0, Math.min(band, CALIB.bands.length - 1));
  }

  // Theme-aware strictness: uses per-theme calibration if available
  // themes: array of theme indices [0, 5, 7, ...]
  function strictness(rating, themes) {
    let n = CALIB.n ? interp(CALIB.bands, CALIB.n, rating) : 12;
    let cap = CALIB.cap ? interp(CALIB.bands, CALIB.cap, rating) : 9;

    // If we have per-theme calibration and themes, use the average of them
    if (CALIB.themes && themes && themes.length > 0) {
      const bandIdx = ratingToBandIdx(rating);
      let themeN = 0, themeCapSum = 0, themeCount = 0;

      for (const themeIdx of themes) {
        const theme = CALIB.themes[themeIdx];
        if (theme && theme.n && theme.cap) {
          themeN += theme.n[bandIdx] || theme.n[theme.n.length - 1];
          themeCapSum += theme.cap[bandIdx] || theme.cap[theme.cap.length - 1];
          themeCount++;
        }
      }

      if (themeCount > 0) {
        n = themeN / themeCount;
        cap = themeCapSum / themeCount;
      }
    }

    return {
      n: Math.max(1, Math.round(n)),
      cap: cap,
    };
  }

  function winPct(cp, mate) {
    if (mate !== null && mate !== undefined) return mate > 0 ? 100 : 0;
    return 50 + 50 * (2 / (1 + Math.exp(-0.00368208 * cp)) - 1);
  }

  // moves: [[uci, cp, mate]] best first -> [{uci, cp, mate, loss, rank, ok}]
  // themes: optional array of theme indices for per-theme strictness
  function grade(moves, rating, themes) {
    const { n, cap } = strictness(rating, themes);
    const w = moves.map(([, cp, mate]) => winPct(cp, mate));
    const w0 = Math.max(...w);
    return moves.map(([uci, cp, mate], i) => {
      const loss = w0 - w[i];
      const rank = 1 + w.filter((x) => x - w[i] > TIE).length;
      return { uci, cp, mate, loss, rank, ok: rank <= n && loss <= cap };
    });
  }

  // Baseline: how often players at this rating make an acceptable move
  // in positions with a theme (from the sampled games), interpolated.
  function baselineRate(theme, rating) {
    const bands = Object.keys(CALIB.baseline || {}).map(Number).sort((a, b) => a - b);
    if (!bands.length) return 0.5;
    const ys = bands.map((b) => {
      const e = CALIB.baseline[b][theme];
      return e ? e[0] : 0.5;
    });
    return interp(bands, ys, rating);
  }

  // ------------------------------------------------------------
  // Storage
  // ------------------------------------------------------------

  // seen: positions already shown (hashes), so nothing is asked twice.
  // themes: name -> {n, obs, exp}: answers, acceptable answers, and the
  // acceptable answers a typical player at the rating *at that time* would give.
  function fresh() {
    return { v: 1, seen: "", themes: {}, total: { n: 0, ok: 0, best: 0 }, recent: [], created: Date.now() };
  }
  let state = fresh();
  let seen = new Set();
  let storageOk = true;

  function load() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (raw) state = Object.assign(fresh(), JSON.parse(raw));
    } catch (e) {
      storageOk = false;
    }
    seen = new Set(state.seen ? state.seen.split(",") : []);
  }

  function save() {
    try {
      state.seen = [...seen].join(",");
      localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
    } catch (e) {
      if (storageOk) alert("Best Move progress could not be saved: browser storage is unavailable.");
      storageOk = false;
    }
  }

  // cyrb53: a 53-bit string hash, plenty for a few thousand positions
  function hash(str) {
    let h1 = 0xdeadbeef, h2 = 0x41c6ce57;
    for (let i = 0; i < str.length; i++) {
      const ch = str.charCodeAt(i);
      h1 = Math.imul(h1 ^ ch, 2654435761);
      h2 = Math.imul(h2 ^ ch, 1597334677);
    }
    h1 = Math.imul(h1 ^ (h1 >>> 16), 2246822507) ^ Math.imul(h2 ^ (h2 >>> 13), 3266489909);
    h2 = Math.imul(h2 ^ (h2 >>> 16), 2246822507) ^ Math.imul(h1 ^ (h1 >>> 13), 3266489909);
    return (4294967296 * (2097151 & h2) + (h1 >>> 0)).toString(36);
  }

  // ------------------------------------------------------------
  // Pool: static shards (work from file://) plus rows from serve.py
  // ------------------------------------------------------------

  // Row: [id, key, band, source, ply, themes, moves, played, desc, playedExtra?]
  const pool = new Map(); // key -> row
  let lastId = 0;
  let poolReady = false;

  function addRows(rows) {
    for (const r of rows) {
      if (!pool.has(r[1])) pool.set(r[1], r);
      if (r[0] > lastId) lastId = r[0];
    }
  }

  function loadScript(src) {
    return new Promise((resolve) => {
      const s = document.createElement("script");
      s.src = src;
      s.onload = () => resolve(true);
      s.onerror = () => resolve(false);
      document.head.appendChild(s);
    });
  }

  async function loadPool() {
    if (poolReady || !MANIFEST) return;
    poolReady = true;
    for (const [file] of MANIFEST.shards) {
      await loadScript(`puzzles/${file}?v=${encodeURIComponent(MANIFEST.generated)}`);
      for (const shard of window.BEST_POOL || []) addRows(shard);
      window.BEST_POOL = [];
      if (!current && tabActive()) nextPosition();
    }
    lastId = Math.max(lastId, MANIFEST.maxId);
    pollServer();
  }

  // With serve.py running, positions generated since the export arrive here
  async function pollServer() {
    if (!/^https?:/.test(location.protocol)) return;
    try {
      for (;;) {
        const res = await fetch(`/api/pool?after=${lastId}&limit=500`, { cache: "no-store" });
        if (!res.ok) break;
        const { rows } = await res.json();
        if (!rows.length) break;
        addRows(rows);
        if (!current && tabActive()) nextPosition();
      }
      updateStatus();
    } catch (e) {
      /* static mode: the pool is whatever was exported */
    }
    setTimeout(pollServer, 30000);
  }

  // ------------------------------------------------------------
  // Choosing the next position
  // ------------------------------------------------------------

  function currentRating() {
    const t = window.__trainer;
    const r = t && t.store().settings && t.store().settings.rating;
    return r || null;
  }

  function randNormal() {
    return Math.sqrt(-2 * Math.log(1 - Math.random())) * Math.cos(2 * Math.PI * Math.random());
  }

  // Marsaglia-Tsang
  function randGamma(k) {
    if (k < 1) return randGamma(k + 1) * Math.pow(Math.random(), 1 / k);
    const d = k - 1 / 3, c = 1 / Math.sqrt(9 * d);
    for (;;) {
      let x, v;
      do {
        x = randNormal();
        v = 1 + c * x;
      } while (v <= 0);
      v = v * v * v;
      const u = Math.random();
      if (u < 1 - 0.0331 * x ** 4 || Math.log(u) < 0.5 * x * x + d * (1 - v + Math.log(v))) return d * v;
    }
  }
  function randBeta(a, b) {
    const x = randGamma(a), y = randGamma(b);
    return x / (x + y);
  }

  // Candidates the rating can use: unseen, and informative (a random legal
  // move would pass at most half the time). Nearby ratings first: the
  // window widens until there is a healthy supply.
  const MIN_SUPPLY = 150;
  function candidates(rating) {
    const { n, cap } = strictness(rating);
    const unseen = [];
    for (const row of pool.values()) {
      if (seen.has(rowHash(row))) continue;
      unseen.push(row);
    }
    const byDist = unseen
      .map((row) => [Math.abs(row[2] + 50 - rating), row])
      .sort((a, b) => a[0] - b[0]);
    let out = [];
    for (const [dist, row] of byDist) {
      if (out.length >= MIN_SUPPLY && dist > out.window) break;
      const g = grade(row[6], rating, row[5]);
      const acceptable = g.filter((m) => m.ok).length;
      const legal = Math.max(row[6].length, legalCount(row[1]));
      if (acceptable / legal > 0.5) continue;
      out.push(row);
      if (out.length === MIN_SUPPLY) out.window = dist;
    }
    if (!out.length) out = unseen; // never run dry because of the filter
    return out;
  }

  function rowHash(row) {
    return row.h || (row.h = hash(row[1]));
  }

  const legalCache = new Map();
  function legalCount(key) {
    let n = legalCache.get(key);
    if (n === undefined) {
      n = new Chess(key + " 0 1").moves().length;
      legalCache.set(key, n);
      if (legalCache.size > 5000) legalCache.clear();
    }
    return n;
  }

  // Thompson sampling over themes: draw a plausible true accuracy for each
  // theme from what you have shown (re-expressed at today's rating via the
  // baseline), and practise the theme whose draw falls furthest below what a
  // typical player at your rating manages. Untried themes are uncertain, so
  // they get drawn too; strong themes drop out on their own.
  function themeDeficit(name, rating) {
    const idx = MANIFEST.themes.indexOf(name);
    const p = baselineRate(idx, rating);
    const t = state.themes[name] || { n: 0, obs: 0, exp: 0 };
    const adj = Math.min(t.n, Math.max(0, p * t.n + (t.obs - t.exp)));
    const prior = 2;
    return p - randBeta(prior * p + adj + 1e-3, prior * (1 - p) + (t.n - adj) + 1e-3);
  }

  function choosePosition(rating, restrictThemes) {
    const cands = candidates(rating);
    if (!cands.length) return null;
    const byTheme = new Map();
    for (const row of cands) {
      for (const ti of row[5]) {
        const name = MANIFEST.themes[ti];
        if (restrictThemes && !restrictThemes.includes(name)) continue;
        if (!byTheme.has(name)) byTheme.set(name, []);
        byTheme.get(name).push(row);
      }
    }
    if (!byTheme.size) return cands[Math.floor(Math.random() * cands.length)];
    let best = null, bestScore = -Infinity;
    for (const name of byTheme.keys()) {
      const s = themeDeficit(name, rating);
      if (s > bestScore) [best, bestScore] = [name, s];
    }
    const list = byTheme.get(best);
    return list[Math.floor(Math.random() * list.length)];
  }

  // ------------------------------------------------------------
  // Board
  // ------------------------------------------------------------

  const boardEl = $("best-board");
  const arrowsEl = $("best-arrows");
  let orientation = "w";
  let selected = null;
  let drag = null;
  let current = null; // {row, chess, rating, graded, answered, userUci}
  let pendingRetry = null; // themes of the last mistake

  function squareAt(row, col) {
    return orientation === "w" ? FILES[col] + (8 - row) : FILES[7 - col] + (row + 1);
  }
  function visualPos(square) {
    const file = FILES.indexOf(square[0]);
    const rank = Number(square[1]);
    return orientation === "w" ? { col: file, row: 8 - rank } : { col: 7 - file, row: rank - 1 };
  }
  function pieceSvg(piece) {
    const sym = piece.color === "w" ? piece.type.toUpperCase() : piece.type;
    return `<svg class="piece" viewBox="0 0 45 45" data-piece="${sym}">${window.PIECE_SVG[sym]}</svg>`;
  }

  function renderBoard() {
    const chess = current.chess;
    const targets = selected && !current.answered
      ? chess.moves({ square: selected, verbose: true }).map((m) => m.to)
      : [];
    const hl = current.answered && current.userUci ? [current.userUci.slice(0, 2), current.userUci.slice(2, 4)] : [];
    let html = "";
    for (let row = 0; row < 8; row++) {
      for (let col = 0; col < 8; col++) {
        const sq = squareAt(row, col);
        const piece = chess.get(sq);
        const light = (FILES.indexOf(sq[0]) + Number(sq[1])) % 2 === 1;
        const cls = ["sq", light ? "light" : "dark"];
        if (hl.includes(sq)) cls.push("last");
        if (sq === selected) cls.push("sel");
        if (targets.includes(sq)) cls.push("target", piece ? "occupied" : "");
        let coords = "";
        if (col === 0) coords += `<span class="coord rank">${sq[1]}</span>`;
        if (row === 7) coords += `<span class="coord file">${sq[0]}</span>`;
        html += `<div class="${cls.join(" ")}" data-sq="${sq}">${coords}${piece ? pieceSvg(piece) : ""}</div>`;
      }
    }
    boardEl.innerHTML = html;
  }

  function drawArrows(arrows) {
    const parts = [];
    for (const { from, to, color, opacity } of arrows) {
      const a = visualPos(from), b = visualPos(to);
      const x1 = a.col + 0.5, y1 = a.row + 0.5, x2 = b.col + 0.5, y2 = b.row + 0.5;
      const len = Math.hypot(x2 - x1, y2 - y1);
      const ux = (x2 - x1) / len, uy = (y2 - y1) / len;
      const head = 0.38, ex = x2 - ux * head, ey = y2 - uy * head;
      const px = -uy * 0.2, py = ux * 0.2;
      const op = opacity ?? 0.85;
      parts.push(
        `<line x1="${x1}" y1="${y1}" x2="${ex}" y2="${ey}" stroke="${color}" stroke-width="0.17" stroke-linecap="round" opacity="${op}"/>`,
        `<polygon points="${x2},${y2} ${ex + px},${ey + py} ${ex - px},${ey - py}" fill="${color}" opacity="${op}"/>`
      );
    }
    arrowsEl.innerHTML = parts.join("");
  }

  function canMoveFrom(sq) {
    if (!current || current.answered) return false;
    const p = current.chess.get(sq);
    return p && p.color === current.chess.turn();
  }

  function tryMove(from, to) {
    const legal = current.chess.moves({ square: from, verbose: true }).find((m) => m.to === to);
    if (!legal) return false;
    submit(from + to + (legal.promotion ? "q" : ""));
    return true;
  }

  boardEl.addEventListener("pointerdown", (e) => {
    if (!current || current.answered) return;
    const sqEl = e.target.closest(".sq");
    if (!sqEl) return;
    const sq = sqEl.dataset.sq;
    if (selected && selected !== sq && tryMove(selected, sq)) return;
    if (canMoveFrom(sq)) {
      selected = sq;
      renderBoard();
      const pieceEl = boardEl.querySelector(`[data-sq="${sq}"] .piece`);
      if (pieceEl) {
        const size = pieceEl.getBoundingClientRect().width;
        const ghost = pieceEl.cloneNode(true);
        ghost.classList.add("drag-ghost");
        ghost.style.width = ghost.style.height = size + "px";
        drag = { from: sq, ghost, pieceEl, size, moved: false, x: e.clientX, y: e.clientY };
      }
    } else if (selected) {
      selected = null;
      renderBoard();
    }
  });

  window.addEventListener("pointermove", (e) => {
    if (!drag) return;
    if (!drag.moved && Math.hypot(e.clientX - drag.x, e.clientY - drag.y) > 4) {
      drag.moved = true;
      document.body.appendChild(drag.ghost);
      drag.pieceEl.classList.add("dragging");
    }
    if (drag.moved) {
      drag.ghost.style.left = e.clientX - drag.size / 2 + "px";
      drag.ghost.style.top = e.clientY - drag.size / 2 + "px";
    }
  });

  window.addEventListener("pointerup", (e) => {
    if (!drag) return;
    const d = drag;
    drag = null;
    d.ghost.remove();
    d.pieceEl.classList.remove("dragging");
    if (!d.moved) return;
    const el = document.elementFromPoint(e.clientX, e.clientY);
    const sqEl = el && el.closest(".sq");
    if (!sqEl || !tryMove(d.from, sqEl.dataset.sq)) renderBoard();
  });

  // ------------------------------------------------------------
  // Flow
  // ------------------------------------------------------------

  function tabActive() {
    return document.body.dataset.tab === "best";
  }

  function evalText(key, cp, mate) {
    const whiteToMove = key.split(" ")[1] === "w";
    if (mate !== null && mate !== undefined) {
      const m = whiteToMove ? mate : -mate;
      return (m > 0 ? "+" : "−") + "M" + Math.abs(m);
    }
    const v = whiteToMove ? cp : -cp;
    return (v >= 0 ? "+" : "−") + (Math.abs(v) / 100).toFixed(2);
  }

  function updateStatus() {
    const rating = currentRating();
    const unseenCount = [...pool.values()].filter((r) => !seen.has(rowHash(r))).length;
    const t = state.total;
    $("best-status").textContent =
      `Rating ${rating || "?"}` +
      ` · ${t.n} answered` + (t.n ? ` · ${Math.round((100 * t.ok) / t.n)}% good enough, ${Math.round((100 * t.best) / t.n)}% best` : "") +
      ` · ${unseenCount.toLocaleString()} unseen positions` +
      (/^https?:/.test(location.protocol) ? "" : " (open with serve.py for endless new positions)");
  }

  function nextPosition() {
    selected = null;
    const rating = currentRating();
    const empty = $("best-empty");
    if (!MANIFEST) {
      empty.hidden = false;
      empty.textContent = "No Best Move positions yet. Run: python3 -m bm.generate, then python3 -m bm.export";
      $("best-trainer").hidden = true;
      return;
    }
    if (!rating) return;
    const row = choosePosition(rating, pendingRetry);
    pendingRetry = null;
    if (!row) {
      current = null;
      $("best-trainer").hidden = true;
      empty.hidden = false;
      empty.textContent = poolReady && pool.size
        ? "You have seen every available position. Run serve.py --generate (or python3 -m bm.generate) for more."
        : "Loading positions…";
      updateStatus();
      return;
    }
    empty.hidden = true;
    $("best-trainer").hidden = false;
    const chess = new Chess(row[1] + " 0 1");
    current = { row, chess, rating, answered: false };
    orientation = chess.turn();
    $("best-prompt").textContent = `Find a good move for ${orientation === "w" ? "White" : "Black"}`;
    $("best-sub").textContent = "";
    $("best-result").hidden = true;
    $("best-actions").hidden = false;
    $("best-next").hidden = true;
    $("best-hint").textContent = "Drag or click a piece. The best moves and any move that is good enough at your rating count.";
    drawArrows([]);
    renderBoard();
    updateStatus();
    renderThemes();
  }

  function submit(uci) {
    if (!current || current.answered) return;
    reveal(uci);
  }

  function sanOf(chess, uci) {
    const c = new Chess(chess.fen());
    const m = c.move({ from: uci.slice(0, 2), to: uci.slice(2, 4), promotion: uci[4] });
    return m ? m.san : uci;
  }

  function reveal(userUci) {
    const row = current.row;
    const key = row[1];
    const rating = currentRating() || current.rating;
    current.answered = true;
    current.userUci = userUci;
    selected = null;
    const graded = grade(row[6], rating, row[5]);
    const { n, cap } = strictness(rating, row[5]);
    const mine = userUci ? graded.find((g) => g.uci === userUci) : null;
    const outcome = !userUci ? "skip" : mine && mine.rank === 1 ? "best" : mine && mine.ok ? "good" : "bad";
    const acceptable = graded.filter((g) => g.ok);

    // Record (a skipped position counts as a miss)
    seen.add(rowHash(row));
    const expected = {};
    state.total.n++;
    if (outcome === "best" || outcome === "good") state.total.ok++;
    if (outcome === "best") state.total.best++;
    for (const ti of row[5]) {
      const name = MANIFEST.themes[ti];
      const t = (state.themes[name] = state.themes[name] || { n: 0, obs: 0, exp: 0 });
      t.n++;
      if (outcome === "best" || outcome === "good") t.obs++;
      t.exp += baselineRate(ti, rating);
      expected[name] = true;
    }
    state.recent.push([Date.now(), outcome === "best" ? 2 : outcome === "good" ? 1 : 0, row[2]]);
    if (state.recent.length > 300) state.recent.splice(0, state.recent.length - 300);
    save();
    pendingRetry = outcome === "bad" || outcome === "skip" ? row[5].map((ti) => MANIFEST.themes[ti]) : null;

    // Board feedback
    const arrows = [];
    graded.forEach((g) => {
      if (g.ok) {
        arrows.push({
          from: g.uci.slice(0, 2), to: g.uci.slice(2, 4),
          color: g.rank === 1 ? "#15781b" : "#2f8f9d", opacity: g.rank === 1 ? 0.9 : 0.55,
        });
      }
    });
    if (userUci && !(mine && mine.ok)) arrows.push({ from: userUci.slice(0, 2), to: userUci.slice(2, 4), color: "#c8402f" });
    renderBoard();
    drawArrows(arrows.reverse());

    // Text
    const bestSan = sanOf(current.chess, graded[0].uci);
    let headline;
    if (outcome === "skip") headline = `Best move: <b>${bestSan}</b>`;
    else {
      const san = sanOf(current.chess, userUci);
      if (outcome === "best") headline = `Best: <b>${san}</b>`;
      else if (outcome === "good") headline = `Good enough: <b>${san}</b> <span class="muted">(best was ${bestSan}, costs ${mine.loss.toFixed(1)} points of win chance)</span>`;
      else if (mine) headline = `Mistake: <b>${san}</b> <span class="muted">(rank ${mine.rank}, costs ${mine.loss.toFixed(1)} points of win chance; best was ${bestSan})</span>`;
      else headline = `Mistake: <b>${san}</b> <span class="muted">(outside the top ${row[6].length}; best was ${bestSan})</span>`;
    }
    const only = acceptable.length === 1 ? ` <span class="tag">only move</span>` : "";
    const lines = graded.slice(0, 8).map((g, i) => {
      const san = sanOf(current.chess, g.uci);
      const flag = g.ok ? "✓" : "·";
      const you = g.uci === userUci ? " ← you" : "";
      const d = i < 3 && row[8][i] ? ` <span class="muted">${row[8][i]}</span>` : "";
      return `<li class="${g.ok ? "ok" : ""}">${flag} <b>${san}</b> ${evalText(key, g.cp, g.mate)} <span class="muted">−${g.loss.toFixed(1)}</span>${d}${you}</li>`;
    }).join("");
    const names = row[5].map((ti) => MANIFEST.themes[ti]).join(" · ");
    const res = $("best-result");
    res.className = "result " + (outcome === "best" || outcome === "good" ? "correct" : "wrong");
    res.innerHTML =
      `<div class="big">${headline}${only}</div>` +
      `<ul class="moves">${lines}</ul>` +
      `<div class="meta">Themes: ${names}. At rating ${rating} a move is good enough if it ranks in the top ${n} and costs at most ${cap.toFixed(1)} points of win chance. ` +
      `Position from ${row[3] === 0 ? "a real game at your level" : "a simulated game"}, stockfish depth ${MANIFEST.depth || 14}.</div>`;
    res.hidden = false;
    $("best-actions").hidden = true;
    $("best-next").hidden = false;
    $("best-hint").textContent = pendingRetry
      ? "Next: a different position with the same ideas. Press Space or Enter."
      : "Press Space or Enter for the next position.";
    updateStatus();
    renderThemes();
  }

  // ------------------------------------------------------------
  // Theme report
  // ------------------------------------------------------------

  function renderThemes() {
    const rating = currentRating();
    if (!rating || !MANIFEST) return;
    const rows = Object.entries(state.themes)
      .filter(([, t]) => t.n >= 3)
      .map(([name, t]) => {
        const ti = MANIFEST.themes.indexOf(name);
        const expRate = t.exp / t.n;
        return { name, n: t.n, rate: t.obs / t.n, exp: expRate };
      })
      .sort((a, b) => a.rate - a.exp - (b.rate - b.exp));
    $("best-themes").innerHTML = rows.length
      ? rows.map((r) => {
          const diff = Math.round((r.rate - r.exp) * 100);
          return `<tr><td>${r.name}</td><td>${r.n}</td><td>${Math.round(r.rate * 100)}%</td>` +
            `<td>${Math.round(r.exp * 100)}%</td><td class="${diff < -5 ? "neg" : diff > 5 ? "pos" : ""}">${diff > 0 ? "+" : ""}${diff}</td></tr>`;
        }).join("")
      : `<tr><td colspan="5" class="muted">Answer a few positions to see your themes.</td></tr>`;
  }

  // ------------------------------------------------------------
  // Tabs and wiring
  // ------------------------------------------------------------

  function setTab(tab) {
    document.body.dataset.tab = tab;
    $("tab-open").classList.toggle("active", tab === "open");
    $("tab-best").classList.toggle("active", tab === "best");
    $("best").hidden = tab !== "best";
    if (tab === "best") {
      loadPool();
      if (!current) nextPosition();
      else renderBoard();
      updateStatus();
      renderThemes();
    }
  }
  $("tab-open").addEventListener("click", () => setTab("open"));
  $("tab-best").addEventListener("click", () => setTab("best"));
  $("best-skip").addEventListener("click", () => current && !current.answered && reveal(null));
  $("best-next").addEventListener("click", nextPosition);
  $("best-rating").addEventListener("click", () => $("btn-settings").click());
  $("best-reset").addEventListener("click", () => {
    if (!confirm("Forget all Best Move progress, including which positions you have seen? This cannot be undone (use Back up first).")) return;
    state = fresh();
    seen = new Set();
    save();
    nextPosition();
    renderThemes();
  });

  document.addEventListener("keydown", (e) => {
    if (!tabActive() || $("settings").open || !current) return;
    if (current.answered && (e.key === " " || e.key === "Enter")) {
      e.preventDefault();
      nextPosition();
    }
  });

  // A rating change (from the opening trainer's rating dialog) applies at once
  window.addEventListener("trainer-rating", () => {
    if (!tabActive()) return;
    if (current && !current.answered) {
      updateStatus();
      return;
    }
    nextPosition();
  });

  load();

  window.BestMove = {
    exportState: () => Object.assign({}, state, { seen: [...seen].join(",") }),
    importState: (data) => {
      if (!data || typeof data !== "object") return;
      state = Object.assign(fresh(), data);
      seen = new Set(state.seen ? state.seen.split(",") : []);
      save();
    },
    // read-only hooks for tests
    _test: { strictness, grade, state: () => state, seen: () => seen, pool: () => pool, hash, choosePosition, candidates, current: () => current },
  };
})();
