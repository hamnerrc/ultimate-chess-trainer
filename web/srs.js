// Anki-style (SM-2) spaced repetition. Pure functions; no DOM or storage.
(function (root) {
  "use strict";

  const MINUTE = 60 * 1000;
  const DAY = 24 * 60 * MINUTE;

  const CONFIG = {
    learnSteps: [1, 10], // minutes
    relearnSteps: [10], // minutes
    graduatingInterval: 1, // days
    easyInterval: 4, // days
    startingEase: 2.5,
    minEase: 1.3,
    hardFactor: 1.2,
    easyBonus: 1.3,
    dayStartsAtHour: 4, // like Anki: reviews roll over at 4 am
    learnAheadMinutes: 20,
  };

  const AGAIN = 1, HARD = 2, GOOD = 3, EASY = 4;

  function newCard() {
    return { state: "new", step: 0, due: 0, interval: 0, ease: CONFIG.startingEase, reps: 0, lapses: 0 };
  }

  // Start of the current "Anki day" (4 am local) for timestamp `now`.
  function dayStart(now) {
    const d = new Date(now);
    d.setHours(CONFIG.dayStartsAtHour, 0, 0, 0);
    if (d.getTime() > now) d.setDate(d.getDate() - 1);
    return d.getTime();
  }

  function dueInDays(now, days) {
    const d = new Date(dayStart(now));
    d.setDate(d.getDate() + days);
    return d.getTime();
  }

  // Deterministic ±5% fuzz so cards learned together spread out.
  function fuzz(interval, seed) {
    if (interval < 3) return interval;
    let h = 0;
    for (let i = 0; i < seed.length; i++) h = (h * 31 + seed.charCodeAt(i)) | 0;
    const f = ((Math.abs(h) % 1000) / 1000 - 0.5) * 0.1;
    return Math.max(1, Math.round(interval * (1 + f)));
  }

  function stepsFor(card) {
    return card.state === "relearning" ? CONFIG.relearnSteps : CONFIG.learnSteps;
  }

  // Returns a new card state after answering with `grade` at time `now`.
  function answer(card, grade, now, seed = "") {
    const c = Object.assign({}, card);
    c.reps += 1;

    if (c.state === "new") {
      c.state = "learning";
      c.step = 0;
    }

    if (c.state === "learning" || c.state === "relearning") {
      const steps = stepsFor(c);
      const relearning = c.state === "relearning";
      if (grade === AGAIN) {
        c.step = 0;
        c.due = now + steps[0] * MINUTE;
      } else if (grade === HARD) {
        const delay = c.step === 0 && steps.length > 1 ? (steps[0] + steps[1]) / 2 : steps[c.step];
        c.due = now + delay * MINUTE;
      } else if (grade === GOOD) {
        c.step += 1;
        if (c.step >= steps.length) {
          c.state = "review";
          c.interval = relearning ? Math.max(1, c.interval) : CONFIG.graduatingInterval;
          c.due = dueInDays(now, c.interval);
        } else {
          c.due = now + steps[c.step] * MINUTE;
        }
      } else {
        c.state = "review";
        c.interval = relearning ? Math.max(1, c.interval) + 1 : CONFIG.easyInterval;
        c.due = dueInDays(now, c.interval);
      }
      return c;
    }

    // Review card
    if (grade === AGAIN) {
      c.lapses += 1;
      c.ease = Math.max(CONFIG.minEase, c.ease - 0.2);
      c.interval = 1;
      c.state = "relearning";
      c.step = 0;
      c.due = now + CONFIG.relearnSteps[0] * MINUTE;
      return c;
    }
    let interval;
    if (grade === HARD) {
      interval = Math.max(c.interval + 1, c.interval * CONFIG.hardFactor);
      c.ease = Math.max(CONFIG.minEase, c.ease - 0.15);
    } else if (grade === GOOD) {
      interval = Math.max(c.interval + 1, c.interval * c.ease);
    } else {
      interval = Math.max(c.interval + 1, c.interval * c.ease * CONFIG.easyBonus);
      c.ease += 0.15;
    }
    c.interval = fuzz(Math.round(interval), seed + c.reps);
    c.due = dueInDays(now, c.interval);
    return c;
  }

  // Human-readable delay until the card would next be due for each grade.
  function previewLabels(card, now, seed = "") {
    const out = {};
    for (const g of [AGAIN, HARD, GOOD, EASY]) {
      const n = answer(card, g, now, seed);
      out[g] = formatDelay(n.due - now);
    }
    return out;
  }

  function formatDelay(ms) {
    if (ms < 60 * MINUTE) return `${Math.max(1, Math.round(ms / MINUTE))}m`;
    if (ms < DAY) return `${Math.round(ms / (60 * MINUTE))}h`;
    const days = ms / DAY;
    if (days < 30) return `${Math.round(days)}d`;
    if (days < 365) return `${(days / 30).toFixed(1)}mo`;
    return `${(days / 365).toFixed(1)}y`;
  }

  function isLearning(card) {
    return card.state === "learning" || card.state === "relearning";
  }

  const api = { CONFIG, AGAIN, HARD, GOOD, EASY, MINUTE, DAY, newCard, answer, previewLabels, formatDelay, dayStart, isLearning };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.SRS = api;
})(this);
