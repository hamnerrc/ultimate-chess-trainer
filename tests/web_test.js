// Injected into a copy of web/index.html by tests/test_web.py.
// PHASE is set by the runner: 1 = first visit, 2 = after reload.
(function () {
  const out = [];
  const T = window.__trainer;
  const $ = (id) => document.getElementById(id);
  const check = (cond, msg) => out.push((cond ? "PASS " : "FAIL ") + msg);

  function click(sq) {
    const el = document.querySelector(`#board [data-sq="${sq}"]`);
    el.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, clientX: 0, clientY: 0 }));
    window.dispatchEvent(new PointerEvent("pointerup", { bubbles: true, clientX: 0, clientY: 0 }));
  }
  function key(k) { document.dispatchEvent(new KeyboardEvent("keydown", { key: k })); }
  const visibleGrades = () => [...document.querySelectorAll("#actions-grade button")].filter((b) => getComputedStyle(b).display !== "none" && b.offsetParent !== null).map((b) => b.textContent.replace(/\d.*$/, "").trim());

  function finish() {
    document.body.setAttribute("data-test-result", JSON.stringify(out));
  }

  try {
    check($("settings").open, "rating dialog shown on load");

    if (PHASE === 1) {
      $("in-rating").value = 850; $("in-count").value = 10; $("in-new").value = 3;
      $("in-rating").dispatchEvent(new Event("input"));
      check(/Opponents rated 750–1150/.test($("opp-range").textContent), "opponent range is rating -100..+300: " + $("opp-range").textContent);
      $("settings-form").requestSubmit();
      $("settings").close();

      check(!$("trainer").hidden, "trainer visible after start");
      check($("count-new").textContent === "3", "new count limited to 3/day: " + $("count-new").textContent);

      // Card 1: play the best move by clicking
      let c = T.current();
      const first = c.key;
      check(c.key === window.OPENING_DATA.cards[window.OPENING_DATA.bands["800"][0][0]][0], "first card is the top-ranked position for the band");
      const turn = c.key.split(" ")[1];
      const topLeft = document.querySelector("#board .sq").dataset.sq;
      check(topLeft === (turn === "w" ? "a8" : "h1"), "board oriented from side to move (top-left " + topLeft + ")");

      // illegal move attempt is ignored
      click(c.best.slice(0, 2)); click(c.best.slice(0, 2) === "e2" ? "e5" : "a5");
      check(!T.current().answered, "illegal move does not answer the card");

      click(c.best.slice(0, 2)); click(c.best.slice(2, 4));
      c = T.current();
      check(c.answered && c.correct, "best move graded correct");
      check(/Correct/.test($("result").textContent), "result says correct");
      const note = document.querySelector("#result .note");
      check(note && note.querySelector("b") && note.textContent.length > 5, "caption with opening name shown: " + (note && note.textContent));
      check(visibleGrades().join(",") === "Again,Hard,Good,Easy", "all grade buttons shown: " + visibleGrades());
      key("3");
      check(T.store().cards[first] && T.store().cards[first].state === "learning", "card saved as learning after Good");
      // Knowing the band's most common position covers its share of games
      const topProb = window.OPENING_DATA.bands["800"][0][1];
      const book = T.bookDepth();
      check(book.reduce((x, y) => x + y, 0) > 0 && Math.abs(book.find((x) => x > 0) - topProb) < 1e-9,
        `book depth counts the known card (${book.map((x) => x.toFixed(3))} vs ${topProb})`);
      check(new RegExp("Perfect play at 850: move \\d+ " + "<b>" + Math.round(topProb * 100) + "%</b>").test($("book").innerHTML),
        "perfect-play strip shown: " + $("book").textContent);

      // Card 2: play a wrong but legal move
      c = T.current();
      check(c && c.key !== first, "moved to a different card");
      const chess = new Chess(c.key + " 0 1");
      const wrong = chess.moves({ verbose: true }).find((m) => !c.accepted.includes(m.from + m.to));
      click(wrong.from); click(wrong.to);
      c = T.current();
      check(c.answered && !c.correct, "wrong move graded incorrect");
      check(visibleGrades().join(",") === "Again", "only Again offered after a wrong move: " + visibleGrades());
      const strokes = [...document.querySelectorAll("#arrows line")].map(l => l.getAttribute("stroke"));
      check(strokes.includes("#15781b") && strokes.includes("#c8402f"), "green and red arrows drawn: " + strokes);
      key(" ");
      const s2 = T.store().cards[c.key];
      check(s2 && s2.state === "learning" && s2.step === 0, "wrong answer saved as Again");

      // Card 3: show answer without moving
      c = T.current();
      $("btn-show").click();
      check(T.current().answered && !T.current().correct, "show answer counts as not known");
      key("1");

      check(T.store().introduced && Object.values(T.store().introduced)[0] === 3, "3 new cards introduced today");
      check($("count-new").textContent === "0", "no new cards left today");
      window.localStorage.setItem("__phase1_first", first);
    } else {
      // After reload: settings remembered, progress kept, different rating
      check($("in-rating").value === "850" && $("in-count").value === "10", "previous settings prefilled");
      const before = Object.keys(T.store().cards).length;
      check(before === 3, "3 studied cards persisted across reload: " + before);

      // A studied card that 2000's lines never reach must not be reviewed
      const D = window.OPENING_DATA;
      const reach2000 = new Set(D.bands["2000"].map((e) => D.cards[e[0]][0]));
      const studiedKeys = Object.keys(T.store().cards);
      const unreachable = D.cards.map((c) => c[0]).find((k) => !reach2000.has(k) && !studiedKeys.includes(k));
      T.store().cards[unreachable] = Object.assign({}, T.store().cards[studiedKeys[0]]);
      const expectLearn = studiedKeys.filter((k) => reach2000.has(k)).length;

      $("in-rating").value = 2000; $("in-count").value = 1; $("in-new").value = 5;
      $("settings-form").requestSubmit();
      $("settings").close();
      // New-per-day budget is shared across the day: 5 - 3 already introduced
      const deckNew = T.session().newQueue.length;
      check($("count-new").textContent === String(Math.min(2, deckNew)), "daily new limit shared across ratings: " + $("count-new").textContent);
      check(expectLearn > 0 && Number($("count-learn").textContent) === expectLearn,
        `cards learned at 850 that 2000 reaches still scheduled: ${$("count-learn").textContent} of ${expectLearn}`);
      check(!T.session().reachable.has(unreachable) && (!T.current() || T.current().key !== unreachable) && T.store().cards[unreachable],
        "studied card unreachable at 2000 is kept but not shown");
      const deck = T.session().deck;
      const fromOld = Object.keys(T.store().cards).filter((k) => !deck.has(k)).length;
      check(fromOld >= 2, fromOld + " studied cards are outside the 1-card 2000 deck (kept in storage)");
    }
  } catch (e) {
    out.push("FAIL exception: " + e.message + " " + e.stack);
  }
  finish();
})();
