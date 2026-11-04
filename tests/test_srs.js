// Unit tests for web/srs.js. Run: node tests/test_srs.js
const assert = require("assert");
const SRS = require("../web/srs.js");
const { AGAIN, HARD, GOOD, EASY, MINUTE, DAY } = SRS;

const now = new Date(2026, 9, 17, 12, 0, 0).getTime(); // noon local
const tomorrow4am = new Date(2026, 9, 18, 4, 0, 0).getTime();
const days = (ms) => Math.round((ms - SRS.dayStart(now)) / DAY);

let c = SRS.newCard();

// New card: Good walks the learning steps 1m -> 10m -> graduate (1 day)
c = SRS.answer(c, GOOD, now);
assert.equal(c.state, "learning"); assert.equal(c.due - now, 10 * MINUTE);
c = SRS.answer(c, GOOD, now);
assert.equal(c.state, "review"); assert.equal(c.interval, 1); assert.equal(c.due, tomorrow4am);

// Again on a new card -> 1 minute
let a = SRS.answer(SRS.newCard(), AGAIN, now);
assert.equal(a.state, "learning"); assert.equal(a.due - now, MINUTE);

// Easy on a new card graduates immediately to 4 days
let e = SRS.answer(SRS.newCard(), EASY, now);
assert.equal(e.state, "review"); assert.equal(e.interval, 4); assert.equal(days(e.due), 4);

// Hard on first learning step -> midway between steps (5.5m)
let h = SRS.answer(SRS.newCard(), HARD, now);
assert.equal(h.due - now, 5.5 * MINUTE);

// Review: Good multiplies by ease (2.5)
let r = { state: "review", step: 0, due: now, interval: 10, ease: 2.5, reps: 5, lapses: 0 };
let g = SRS.answer(r, GOOD, now, "k");
assert.ok(g.interval >= 23 && g.interval <= 27, g.interval); assert.equal(g.ease, 2.5);
let hh = SRS.answer(r, HARD, now, "k");
assert.ok(hh.interval >= 11 && hh.interval <= 13, hh.interval); assert.equal(hh.ease, 2.35);
let ee = SRS.answer(r, EASY, now, "k");
assert.ok(ee.interval > g.interval); assert.ok(Math.abs(ee.ease - 2.65) < 1e-9);

// Review lapse -> relearning 10m, ease -0.2, then Good -> 1 day review
let l = SRS.answer(r, AGAIN, now);
assert.equal(l.state, "relearning"); assert.equal(l.lapses, 1); assert.equal(l.due - now, 10 * MINUTE);
assert.ok(Math.abs(l.ease - 2.3) < 1e-9);
l = SRS.answer(l, GOOD, now);
assert.equal(l.state, "review"); assert.equal(l.interval, 1);

// Ease never drops below 1.3
let low = { state: "review", step: 0, due: now, interval: 3, ease: 1.35, reps: 9, lapses: 3 };
assert.equal(SRS.answer(low, AGAIN, now).ease, 1.3);

// Day rollover: at 2 am the "day" started at 4 am yesterday
const twoAm = new Date(2026, 9, 18, 2, 0).getTime();
assert.equal(SRS.dayStart(twoAm), new Date(2026, 9, 17, 4, 0).getTime());

// Labels
const labels = SRS.previewLabels(SRS.newCard(), now);
assert.deepEqual(labels, { 1: "1m", 2: "6m", 3: "10m", 4: "4d" });

console.log("srs: all tests passed");
