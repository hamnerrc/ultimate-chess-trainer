(function () {
  "use strict";

  const DATA = window.OPENING_DATA;
  const STORAGE_KEY = "openingTrainer.v1";
  const FILES = "abcdefgh";

  // ------------------------------------------------------------
  // Data
  // ------------------------------------------------------------

  // key -> {key, best, san, cp, mate, line, last, others, depth, source, notes}
  // best/san/cp/mate: Stockfish's top move; others: its next moves as
  // [uci, san, cp, mate], which a rating band may prefer (see bands).
  // source: "cloud" (Lichess cloud eval) or "local" Stockfish.
  // notes: per move (best, then others) [opening name index, what it does].
  const CARDS = new Map(
    DATA.cards.map(([key, best, san, cp, mate, line, last, others, depth, source, notes]) => [
      key,
      { key, best, san, cp, mate, line, last, others: others || [], depth: depth || DATA.stockfishDepth, source, notes: notes || [] },
    ])
  );
  const CARD_LIST = DATA.cards.map((c) => c[0]);

  function clampRating(r) {
    return Math.min(DATA.maxRating, Math.max(DATA.minRating, r));
  }

  // Rank-ordered [{key, prob, choice}] for a rating (bands are per 100
  // points). choice is null when the answer is Stockfish's top move, else
  // {index into card.others + 1, score, topScore} (players' score %).
  function bandFor(rating) {
    return Math.floor(clampRating(rating) / 100) * 100;
  }

  function deckForRating(rating) {
    const ranked = DATA.bands[String(bandFor(rating))] || [];
    return ranked.map(([i, p, index, score, topScore]) => ({
      key: CARD_LIST[i],
      prob: p,
      choice: index ? { index, score, topScore } : null,
    }));
  }

  // The move to learn in this position at the session's rating.
  function answerFor(card) {
    const choice = session.choices.get(card.key);
    const other = choice && card.others[choice.index - 1];
    if (!other) return { uci: card.best, san: card.san, cp: card.cp, mate: card.mate, choice: null };
    const [uci, san, cp, mate] = other;
    return { uci, san, cp, mate, choice };
  }

  // ------------------------------------------------------------
  // Storage (localStorage; survives reloads and rating changes)
  // ------------------------------------------------------------

  let store = { cards: {}, settings: {}, introduced: {} };
  let storageOk = true;

  function load() {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (raw) store = Object.assign(store, JSON.parse(raw));
    } catch (e) {
      storageOk = false;
    }
  }

  function save() {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(store));
    } catch (e) {
      if (storageOk) alert("Progress could not be saved: browser storage is unavailable.");
      storageOk = false;
    }
  }

  function today() {
    return new Date(SRS.dayStart(Date.now())).toISOString().slice(0, 10);
  }

  function introducedToday() {
    return store.introduced[today()] || 0;
  }

  // ------------------------------------------------------------
  // Session queue
  // ------------------------------------------------------------

  let session = null; // {rating, deck: Map key->prob, choices: Map key->choice, newQueue: [keys]}
  let current = null; // {key, card, answer, chess, answered, correct}

  function startSession(rating, count, newPerDay) {
    store.settings = { rating, count, newPerDay };
    save();
    window.dispatchEvent(new CustomEvent("trainer-rating", { detail: { rating } }));
    const full = deckForRating(rating);
    const deck = full.slice(0, count);
    session = {
      rating,
      newPerDay,
      deck: new Map(deck.map((d) => [d.key, d.prob])),
      // Every position this band's answers reach: reviews come only from
      // these, so a card from another rating's line never shows up
      full,
      reachable: new Set(full.map((d) => d.key)),
      // Line this band's answers take to a card, where it differs from
      // the card's stored line: key -> {line, last}
      // The band's most played move where it is a clear mistake:
      // key -> [uci, san, % of players, reply san, cp, mate, answer cp, answer mate]
      mistakes: new Map(
        Object.entries((DATA.bandMistakes || {})[String(bandFor(rating))] || {}).map(([i, m]) => [CARD_LIST[i], m])
      ),
      lines: new Map(
        Object.entries((DATA.bandLines || {})[String(bandFor(rating))] || {}).map(([i, [line, last]]) => [CARD_LIST[i], { line, last }])
      ),
      // Answers for every reachable card, so reviews outside the chosen
      // count still get the band's answer
      choices: new Map(full.filter((d) => d.choice).map((d) => [d.key, d.choice])),
      // New = cards in this rating's deck never studied, in rank order
      newQueue: deck.filter((d) => !store.cards[d.key]).map((d) => d.key),
    };
    nextCard();
  }

  function newRemaining() {
    return Math.max(0, Math.min(session.newQueue.length, session.newPerDay - introducedToday()));
  }

  // Studied cards, whatever rating they were learned at.
  function studiedAll() {
    return Object.entries(store.cards).filter(([key]) => CARDS.has(key));
  }

  // Studied cards this rating's lines can reach. Others keep their
  // progress and come back at a rating where they occur.
  function studied() {
    return studiedAll().filter(([key]) => session.reachable.has(key));
  }

  function counts(now) {
    let learn = 0, review = 0;
    for (const [, s] of studied()) {
      if (SRS.isLearning(s)) {
        if (s.due <= now + SRS.CONFIG.learnAheadMinutes * SRS.MINUTE) learn++;
      } else if (s.due <= now) review++;
    }
    return { newCount: newRemaining(), learn, review };
  }

  function pickNext(now) {
    const learnAhead = now + SRS.CONFIG.learnAheadMinutes * SRS.MINUTE;
    let learningDue = null, review = null, learningSoon = null;
    for (const [key, s] of studied()) {
      if (SRS.isLearning(s)) {
        if (s.due <= now && (!learningDue || s.due < learningDue.due)) learningDue = { key, due: s.due };
        else if (s.due <= learnAhead && (!learningSoon || s.due < learningSoon.due)) learningSoon = { key, due: s.due };
      } else if (s.due <= now && (!review || s.due < review.due)) {
        review = { key, due: s.due };
      }
    }
    if (learningDue) return learningDue.key;
    if (review) return review.key;
    if (newRemaining() > 0) return session.newQueue[0];
    if (learningSoon) return learningSoon.key;
    return null;
  }

  // ------------------------------------------------------------
  // Board rendering and input
  // ------------------------------------------------------------

  const boardEl = document.getElementById("board");
  const arrowsEl = document.getElementById("arrows");
  let orientation = "w";
  let selected = null;
  let drag = null;

  function squareAt(row, col) {
    // row/col are visual (0 = top-left)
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
    const last = current.path.last;
    const lastSquares = last ? [last.slice(0, 2), last.slice(2, 4)] : [];
    const targets = selected && !current.answered
      ? chess.moves({ square: selected, verbose: true }).map((m) => m.to)
      : [];
    let html = "";
    for (let row = 0; row < 8; row++) {
      for (let col = 0; col < 8; col++) {
        const sq = squareAt(row, col);
        const piece = chess.get(sq);
        const light = (FILES.indexOf(sq[0]) + Number(sq[1])) % 2 === 1;
        const cls = ["sq", light ? "light" : "dark"];
        if (lastSquares.includes(sq)) cls.push("last");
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
    for (const { from, to, color } of arrows) {
      const a = visualPos(from), b = visualPos(to);
      const x1 = a.col + 0.5, y1 = a.row + 0.5, x2 = b.col + 0.5, y2 = b.row + 0.5;
      const len = Math.hypot(x2 - x1, y2 - y1);
      const ux = (x2 - x1) / len, uy = (y2 - y1) / len;
      const head = 0.38, ex = x2 - ux * head, ey = y2 - uy * head;
      const px = -uy * 0.2, py = ux * 0.2;
      parts.push(
        `<line x1="${x1}" y1="${y1}" x2="${ex}" y2="${ey}" stroke="${color}" stroke-width="0.17" stroke-linecap="round" opacity="0.85"/>`,
        `<polygon points="${x2},${y2} ${ex + px},${ey + py} ${ex - px},${ey - py}" fill="${color}" opacity="0.85"/>`
      );
    }
    arrowsEl.innerHTML = parts.join("");
  }

  function canMoveFrom(sq) {
    if (current.answered) return false;
    const p = current.chess.get(sq);
    return p && p.color === current.chess.turn();
  }

  function tryMove(from, to) {
    const legal = current.chess.moves({ square: from, verbose: true }).find((m) => m.to === to);
    if (!legal) return false;
    submitMove(from + to + (legal.promotion ? "q" : ""), legal.san);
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
      startDrag(e, sq, pieceEl);
    } else if (selected) {
      selected = null;
      renderBoard();
    }
  });

  function startDrag(e, sq, pieceEl) {
    if (!pieceEl) return;
    const size = pieceEl.getBoundingClientRect().width;
    const ghost = pieceEl.cloneNode(true);
    ghost.classList.add("drag-ghost");
    ghost.style.width = ghost.style.height = size + "px";
    drag = { from: sq, ghost, pieceEl, size, moved: false, x: e.clientX, y: e.clientY };
    moveGhost(e);
  }

  function moveGhost(e) {
    drag.ghost.style.left = e.clientX - drag.size / 2 + "px";
    drag.ghost.style.top = e.clientY - drag.size / 2 + "px";
  }

  window.addEventListener("pointermove", (e) => {
    if (!drag) return;
    if (!drag.moved && Math.hypot(e.clientX - drag.x, e.clientY - drag.y) > 4) {
      drag.moved = true;
      document.body.appendChild(drag.ghost);
      drag.pieceEl.classList.add("dragging");
    }
    if (drag.moved) moveGhost(e);
  });

  window.addEventListener("pointerup", (e) => {
    if (!drag) return;
    const d = drag;
    drag = null;
    d.ghost.remove();
    d.pieceEl.classList.remove("dragging");
    if (!d.moved) return; // a click: keep the piece selected
    const el = document.elementFromPoint(e.clientX, e.clientY);
    const sqEl = el && el.closest(".sq");
    if (!sqEl || !tryMove(d.from, sqEl.dataset.sq)) renderBoard();
  });

  // ------------------------------------------------------------
  // Card flow
  // ------------------------------------------------------------

  const $ = (id) => document.getElementById(id);

  function formatLine(line) {
    if (!line.length) return "Starting position";
    return line
      .map((san, i) => (i % 2 === 0 ? `${i / 2 + 1}. ${san}` : san))
      .join(" ");
  }

  // move: {cp, mate} for the side to move in key; shown from White's view
  function formatEval(key, move) {
    const whiteToMove = key.split(" ")[1] === "w";
    if (move.mate !== null && move.mate !== undefined) {
      const m = whiteToMove ? move.mate : -move.mate;
      return (m > 0 ? "+" : "−") + "M" + Math.abs(m);
    }
    const cp = whiteToMove ? move.cp : -move.cp;
    return (cp >= 0 ? "+" : "−") + (Math.abs(cp) / 100).toFixed(2);
  }

  // One-line memory aid: the opening's name, what the move does (and why
  // it beats Stockfish's top move here, when the win-rate bias chose it),
  // and the band's common mistake when there is a clear one.
  function caption(card, answer) {
    const [nameIndex, what] = card.notes[answer.choice ? answer.choice.index : 0] || [-1, ""];
    const name = nameIndex >= 0 ? DATA.openings[nameIndex] : "";
    let text = what ? `${answer.san} ${what}.` : "";
    if (answer.choice) {
      text += ` Scores better than ${card.san} at your rating ` +
        `(${answer.choice.score.toFixed(0)}% vs ${answer.choice.topScore.toFixed(0)}%).`;
    }
    const mistake = session.mistakes.get(card.key);
    if (mistake) {
      const [, san, pct, reply, cp, mate, bestCp, bestMate] = mistake;
      text += ` Common mistake: ${san}? (${pct}% at your rating), met by ${reply}: ` +
        `${formatEval(card.key, { cp, mate })} instead of ${formatEval(card.key, { cp: bestCp, mate: bestMate })}.`;
    }
    text = text.trim();
    if (!name && !text) return "";
    return `<div class="note">${name ? `<b>${name}</b>` : ""}${name && text ? " · " : ""}${text}</div>`;
  }

  function updateCounts() {
    const c = counts(Date.now());
    $("count-new").textContent = c.newCount;
    $("count-learn").textContent = c.learn;
    $("count-review").textContent = c.review;
    updateBook();
  }

  // ------------------------------------------------------------
  // Perfect-play depth: how far into the game your known cards carry you
  // ------------------------------------------------------------

  // Got it right the last time it was shown
  function known(key) {
    const s = store.cards[key];
    return !!s && (s.state === "review" || s.step > 0);
  }

  // For each of your move numbers (1, 2, ...): the share of games, weighted
  // by how often this band reaches each position, in which that move and
  // all your earlier ones are cards you know. Averaged over White and Black.
  function bookDepth() {
    // A card's own previous position is the band's card two plies earlier
    const byLine = new Map();
    const lineOf = (key) => (session.lines.get(key) || CARDS.get(key)).line;
    for (const { key } of session.full) byLine.set(lineOf(key).join(" "), key);
    const chain = new Map();
    function knownChain(key) {
      if (chain.has(key)) return chain.get(key);
      const line = lineOf(key);
      const parent = line.length >= 2 ? byLine.get(line.slice(0, -2).join(" ")) : null;
      const ok = known(key) && (line.length < 2 || (parent !== undefined && knownChain(parent)));
      chain.set(key, ok);
      return ok;
    }
    const share = [];
    for (const { key, prob } of session.full) {
      if (!knownChain(key)) continue;
      const move = Math.floor(lineOf(key).length / 2); // 0-based: your move number - 1
      // prob already includes the 1/2 for playing White or Black
      share[move] = (share[move] || 0) + prob;
    }
    return Array.from(share, (x) => x || 0);
  }

  function updateBook() {
    const share = bookDepth();
    const avg = share.reduce((a, b) => a + b, 0);
    const parts = share
      .map((x, i) => [i + 1, Math.round(x * 100)])
      .filter(([, pct]) => pct >= 1)
      .map(([n, pct]) => `move ${n} <b>${pct}%</b>`);
    $("book").innerHTML = parts.length
      ? `Perfect play at ${session.rating}: ${parts.join(" · ")} · avg <b>${avg.toFixed(1)}</b> moves`
      : `Perfect play at ${session.rating}: learn the first cards to start your opening book`;
  }

  function nextCard() {
    selected = null;
    updateCounts();
    const key = pickNext(Date.now());
    if (!key) return showDone();

    const card = CARDS.get(key);
    const chess = new Chess(key + " 0 1");
    // {line, last}: this rating's own line to the position
    const path = session.lines.get(key) || card;
    current = { key, card, path, answer: answerFor(card), chess, answered: false };
    orientation = chess.turn();

    $("done").hidden = true;
    $("trainer").hidden = false;
    const color = orientation === "w" ? "White" : "Black";
    $("prompt").textContent = `Your move as ${color}`;
    $("line").textContent = formatLine(path.line);
    $("result").hidden = true;
    $("actions-question").hidden = false;
    $("actions-grade").hidden = true;
    $("hint").textContent = "Drag or click a piece to play your move.";
    drawArrows([]);
    renderBoard();
  }

  function submitMove(uci, san) {
    reveal(uci, san);
  }

  function reveal(userUci, userSan) {
    const card = current.card;
    const answer = current.answer;
    current.answered = true;
    // One right move per card, so later cards always follow it
    current.correct = userUci === answer.uci;
    selected = null;

    const arrows = [{ from: answer.uci.slice(0, 2), to: answer.uci.slice(2, 4), color: "#15781b" }];
    if (userUci && !current.correct) {
      arrows.push({ from: userUci.slice(0, 2), to: userUci.slice(2, 4), color: "#c8402f" });
    }
    renderBoard();
    drawArrows(arrows);

    const prob = session.deck.get(current.key);
    const color = orientation === "w" ? "White" : "Black";
    const freq = prob
      ? `Reached in ${(prob * 200).toFixed(prob * 200 < 1 ? 2 : 1)}% of your games as ${color} at this rating.`
      : "";
    const verdict = !userUci
      ? `Best move: <b>${answer.san}</b>`
      : current.correct
        ? `Correct: <b>${userSan}</b>`
        : `You played ${userSan}. Best move: <b>${answer.san}</b>`;

    const res = $("result");
    res.className = "result " + (current.correct ? "correct" : "wrong");
    res.innerHTML =
      `<div class="big">${verdict}</div>` +
      caption(card, answer) +
      `<div class="meta">${answer.san}: Stockfish ${formatEval(card.key, answer)} (${card.source === "cloud" ? "Lichess cloud, " : ""}depth ${card.depth}). ${freq}</div>`;
    res.hidden = false;

    // Wrong or skipped answers can only be graded Again
    const state = store.cards[current.key] || SRS.newCard();
    const labels = SRS.previewLabels(state, Date.now(), current.key);
    for (const btn of document.querySelectorAll("#actions-grade button")) {
      const g = Number(btn.dataset.grade);
      btn.querySelector("small").textContent = labels[g];
      btn.hidden = !current.correct && g !== SRS.AGAIN;
    }
    $("actions-question").hidden = true;
    $("actions-grade").hidden = false;
    $("hint").textContent = current.correct
      ? "Keys: 1 Again · 2 Hard · 3 Good · 4 Easy (Space = Good)"
      : "Press Space or 1 to continue.";
  }

  function grade(g) {
    if (!current || !current.answered) return;
    if (!current.correct) g = SRS.AGAIN;
    const now = Date.now();
    const wasNew = !store.cards[current.key];
    store.cards[current.key] = SRS.answer(store.cards[current.key] || SRS.newCard(), g, now, current.key);
    if (wasNew) {
      store.introduced[today()] = introducedToday() + 1;
      session.newQueue = session.newQueue.filter((k) => k !== current.key);
    }
    save();
    nextCard();
  }

  let doneTimer = null;

  function showDone() {
    current = null;
    $("trainer").hidden = true;
    $("done").hidden = false;
    const now = Date.now();
    let nextDue = Infinity;
    for (const [, s] of studied()) nextDue = Math.min(nextDue, s.due);
    const learned = studiedAll().length;
    const deckSize = session.deck.size;
    const inDeck = [...session.deck.keys()].filter((k) => store.cards[k]).length;
    let text = `You have studied ${inDeck} of the ${deckSize} cards for rating ${session.rating}` +
      (learned > inDeck ? ` (${learned} positions in total across all ratings).` : ".");
    if (session.newQueue.length && newRemaining() === 0) {
      text += ` Daily limit of ${session.newPerDay} new cards reached.`;
    }
    if (nextDue < Infinity) text += ` Next review in ${SRS.formatDelay(Math.max(0, nextDue - now))}.`;
    $("done-text").textContent = text;

    // Learning cards may come due while the page is open
    clearTimeout(doneTimer);
    if (nextDue - now < 60 * SRS.MINUTE) {
      doneTimer = setTimeout(nextCard, Math.max(1000, nextDue - now - SRS.CONFIG.learnAheadMinutes * SRS.MINUTE));
    }
  }

  // ------------------------------------------------------------
  // Settings dialog (shown on every page load)
  // ------------------------------------------------------------

  const dialog = $("settings");

  function updateSettingsNotes() {
    const r = Number($("in-rating").value);
    if (!r) {
      $("opp-range").textContent = "";
      $("count-note").textContent = "";
      return;
    }
    const lo = r - DATA.opponentBelow, hi = r + DATA.opponentAbove;
    const clamped = clampRating(r) !== r ? ` Ratings outside ${DATA.minRating}–${DATA.maxRating} use the nearest supported data.` : "";
    $("opp-range").textContent = `Opponents rated ${lo}–${hi}.${clamped}`;
    const available = deckForRating(r).length;
    const count = Number($("in-count").value) || 0;
    const known = deckForRating(r).slice(0, count).filter((d) => store.cards[d.key]).length;
    $("count-note").textContent =
      `Up to ${available} cards available for this rating.` +
      (count ? ` ${known} of your ${Math.min(count, available)} are already studied.` : "");
  }

  function openSettings() {
    const s = store.settings;
    $("in-rating").value = s.rating || "";
    $("in-count").value = s.count || 200;
    $("in-new").value = s.newPerDay ?? 20;
    $("in-rating").min = 100;
    $("in-rating").max = 3500;
    updateSettingsNotes();
    dialog.showModal();
    $("in-rating").focus();
  }

  $("settings-form").addEventListener("submit", () => {
    const rating = Math.round(Number($("in-rating").value));
    const count = Math.round(Number($("in-count").value));
    const newPerDay = Math.round(Number($("in-new").value));
    startSession(rating, count, newPerDay);
  });
  dialog.addEventListener("cancel", (e) => {
    if (!session) e.preventDefault(); // a rating is required to start
  });
  for (const id of ["in-rating", "in-count"]) $(id).addEventListener("input", updateSettingsNotes);

  $("btn-settings").addEventListener("click", openSettings);
  $("btn-done-settings").addEventListener("click", openSettings);
  $("btn-show").addEventListener("click", () => current && !current.answered && reveal(null, null));
  for (const btn of document.querySelectorAll("#actions-grade button")) {
    btn.addEventListener("click", () => grade(Number(btn.dataset.grade)));
  }

  document.addEventListener("keydown", (e) => {
    if (dialog.open || !current || document.body.dataset.tab === "best") return;
    if (!current.answered) {
      if (e.key === "Enter") reveal(null, null);
      return;
    }
    if (e.key === " ") {
      e.preventDefault();
      grade(current.correct ? SRS.GOOD : SRS.AGAIN);
    } else if (["1", "2", "3", "4"].includes(e.key)) {
      grade(Number(e.key));
    }
  });

  // ------------------------------------------------------------
  // Backup / restore / reset
  // ------------------------------------------------------------

  $("btn-backup").addEventListener("click", () => {
    const withBest = window.BestMove ? Object.assign({}, store, { bestMove: window.BestMove.exportState() }) : store;
    const blob = new Blob([JSON.stringify(withBest, null, 1)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `opening-trainer-${today()}.json`;
    a.click();
    URL.revokeObjectURL(a.href);
  });

  $("file-restore").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    try {
      const data = JSON.parse(await file.text());
      if (!data || typeof data.cards !== "object") throw new Error("not a backup file");
      if (!confirm(`Replace current progress with ${Object.keys(data.cards).length} studied positions from this file?`)) return;
      // Best Move progress rides along in the file but is stored under its own key
      const { bestMove, ...openingData } = data;
      store = Object.assign({ cards: {}, settings: {}, introduced: {} }, openingData);
      save();
      if (bestMove && window.BestMove) window.BestMove.importState(bestMove);
      openSettings();
    } catch (err) {
      alert("Could not restore: " + err.message);
    } finally {
      e.target.value = "";
    }
  });

  $("btn-reset").addEventListener("click", () => {
    if (!confirm("Delete all progress? This cannot be undone (use Back up first).")) return;
    store = { cards: {}, settings: store.settings, introduced: {} };
    save();
    openSettings();
  });

  // ------------------------------------------------------------
  // Start
  // ------------------------------------------------------------

  load();
  openSettings();

  // Read-only hook for tests/test_web.py
  window.__trainer = {
    current: () => current && {
      key: current.key,
      line: current.path.line,
      best: current.answer.uci,
      accepted: [current.answer.uci],
      answered: current.answered,
      correct: current.correct,
    },
    store: () => store,
    bookDepth: () => bookDepth(),
    session: () => session,
  };
})();
