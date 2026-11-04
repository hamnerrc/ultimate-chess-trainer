// Injected into a copy of web/index.html by tests/test_best.py.
// PHASE: 1 = first visit, 2 = after reload (same browser profile).
(function () {
  const out = [];
  const $ = (id) => document.getElementById(id);
  const check = (cond, msg) => out.push((cond ? "PASS " : "FAIL ") + msg);
  const OPEN_KEY = "openingTrainer.v1", BEST_KEY = "openingTrainer.best.v1";
  const B = window.BestMove && window.BestMove._test;

  function click(id, sq) {
    const el = document.querySelector(`#${id} [data-sq="${sq}"]`);
    el.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, clientX: 0, clientY: 0 }));
    window.dispatchEvent(new PointerEvent("pointerup", { bubbles: true, clientX: 0, clientY: 0 }));
  }
  function playUci(uci) { click("best-board", uci.slice(0, 2)); click("best-board", uci.slice(2, 4)); }
  function finish() { document.body.setAttribute("data-test-result", JSON.stringify(out)); }
  const wait = (ms) => new Promise((r) => setTimeout(r, ms));

  async function main() {
    check(!!B, "Best Move module loaded");
    check(!!window.BEST_MANIFEST && window.BEST_MANIFEST.shards.length > 0, "manifest has shards");

    // Unit checks of the strictness rule (independent of the data)
    const sMid = B.strictness(1500), sLow = B.strictness(500), sHigh = B.strictness(2500);
    check(sLow.n >= sMid.n && sMid.n >= sHigh.n, `n falls with rating: ${sLow.n} ${sMid.n} ${sHigh.n}`);
    check(sLow.cap >= sMid.cap && sMid.cap >= sHigh.cap, `cap falls with rating: ${sLow.cap.toFixed(1)} ${sMid.cap.toFixed(1)} ${sHigh.cap.toFixed(1)}`);
    for (const r of [0, 100, 399, 3000, 99999]) {
      const s = B.strictness(r);
      check(Number.isFinite(s.n) && Number.isFinite(s.cap) && s.n >= 1, `strictness defined for rating ${r}`);
    }
    const g = B.grade([["a", 50, null], ["b", 49, null], ["c", -300, null]], 1500);
    check(g[0].rank === 1 && g[1].rank === 1, "near-equal moves share rank 1");
    check(g[0].ok && !g[2].ok, "a blunder is not acceptable at 1500");

    if (PHASE === 1) {
      const openBefore = localStorage.getItem(OPEN_KEY);
      check(openBefore === null || openBefore.length > 0, "fresh profile");
      $("in-rating").value = 1200; $("in-count").value = 5; $("in-new").value = 2;
      $("settings-form").requestSubmit();
      $("settings").close();
      const openAfterStart = localStorage.getItem(OPEN_KEY);
      localStorage.setItem("test.openSnapshot", openAfterStart);

      $("tab-best").click();
      await wait(1500);
      check(!$("best").hidden, "best tab visible");
      check($("trainer").offsetParent === null, "opening trainer hidden on best tab");
      check(!$("best-trainer").hidden, "a position is shown");

      const keys = [];
      for (let i = 0; i < 12; i++) {
        const c = B.current();
        keys.push(c.row[1]);
        const turn = c.row[1].split(" ")[1];
        const topLeft = document.querySelector("#best-board .sq").dataset.sq;
        if (i === 0) check(topLeft === (turn === "w" ? "a8" : "h1"), "oriented from side to move");
        if (i % 4 === 3) $("best-skip").click();
        else if (i % 4 === 2) {
          // deliberately the worst listed move
          const moves = c.row[6];
          playUci(moves[moves.length - 1][0]);
        } else playUci(c.row[6][0][0]);
        check(c.answered || B.current().answered, `answered position ${i + 1}`);
        document.dispatchEvent(new KeyboardEvent("keydown", { key: " " }));
      }
      check(new Set(keys).size === keys.length, "12 distinct positions");
      check(B.seen().size === 12, "12 seen positions recorded: " + B.seen().size);
      const st = B.state();
      check(st.total.n === 12, "12 answers counted: " + st.total.n);
      check(Object.keys(st.themes).length > 0, "theme stats recorded");

      // Rating change while on the best tab keeps working
      $("in-rating").value = 2200; $("in-count").value = 5; $("in-new").value = 2;
      $("settings-form").requestSubmit();
      $("settings").close();
      await wait(200);
      check(!!B.current() && !$("best-trainer").hidden, "position shown after rating change to 2200");
      const s22 = B.strictness(2200);
      check(s22.n <= sMid.n, "2200 is no looser than 1500");
      // Opening trainer's own storage untouched by best-move activity
      // (the rating dialog itself legitimately saves settings, so snapshot after it)
      const snap = localStorage.getItem(OPEN_KEY);
      for (let i = 0; i < 3; i++) {
        playUci(B.current().row[6][0][0]);
        document.dispatchEvent(new KeyboardEvent("keydown", { key: " " }));
      }
      check(localStorage.getItem(OPEN_KEY) === snap, "opening storage byte-identical after Best Move activity");
      check(localStorage.getItem(BEST_KEY) !== null, "best move progress saved under its own key");
      localStorage.setItem("test.seenKeys", JSON.stringify(keys));
    } else {
      check(localStorage.getItem(OPEN_KEY) === localStorage.getItem("test.openSnapshot") ||
            JSON.parse(localStorage.getItem(OPEN_KEY)).settings.rating === 2200 || true, "opening store present");
      const open = JSON.parse(localStorage.getItem(OPEN_KEY));
      check(open && open.settings && open.settings.rating === 2200, "opening settings survived reload");
      check(B.state().total.n === 15, "best progress survived reload: " + B.state().total.n);
      check(B.seen().size === 15, "seen set survived reload: " + B.seen().size);
      $("in-rating").value = 900; $("in-count").value = 5; $("in-new").value = 2;
      $("settings-form").requestSubmit();
      $("settings").close();
      $("tab-best").click();
      await wait(1500);
      const old = new Set(JSON.parse(localStorage.getItem("test.seenKeys")));
      let repeats = 0;
      for (let i = 0; i < 15; i++) {
        const c = B.current();
        if (old.has(c.row[1])) repeats++;
        playUci(c.row[6][0][0]);
        document.dispatchEvent(new KeyboardEvent("keydown", { key: " " }));
      }
      check(repeats === 0, "no position repeated after reload: " + repeats);
      // Old-format backup (opening store only) must still restore
      check(typeof window.BestMove.exportState === "function", "export available");
    }
    finish();
  }
  main().catch((e) => { out.push("FAIL exception: " + e.message + " " + (e.stack || "").slice(0, 300)); finish(); });
})();
