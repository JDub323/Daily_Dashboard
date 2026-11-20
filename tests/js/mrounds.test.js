// The round clock's arithmetic, its drafts and the week it counts.
//
// The clock is a function of the wall clock, so every test here hands it a
// `now` rather than waiting: a 6 x 2:00 card is run in microseconds, and a
// phone that slept through three rounds is one call to `advance`.
//
// `localStorage` is stubbed before the import, as in `mlifts.test.js`.

import assert from "node:assert/strict";
import { beforeEach, describe, it } from "node:test";

const store = new Map();
globalThis.localStorage = {
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => store.set(k, v),
  removeItem: (k) => store.delete(k),
};

const R = await import("../../web/m/rounds.js");
const { sparFirst } = await import("../../web/m/boxing.js");

const T0 = new Date(2026, 10, 18, 17, 0, 0).getTime(); // Wed 18 Nov, 5pm local
const S = 1000;
const TODAY = "2026-11-18";

const card = {
  id: "range", name: "Range", mode: "bag", rounds: 3, round_s: 120, rest_s: 60,
  every: "breathe out", between: "walk",
  round: [{ do: "jab only" }, { do: "jab-cross", holder: "call 1-2" }, { do: "free" }],
};

const types = (events) => events.map((e) => e.type);

beforeEach(() => store.clear());

describe("the clock", () => {
  const plan = R.planOf({ mode: "bag", card });

  it("counts in, then rings round one", () => {
    const s = R.startClock(plan, T0);
    assert.equal(R.reading(s, T0 + 3 * S).phase, "ready");
    const { state, events } = R.advance(s, T0 + R.READY_S * S);
    assert.equal(state.phase, "round");
    assert.deepEqual(types(events), ["start"]);
    assert.equal(R.reading(state, T0 + R.READY_S * S).focus, "jab only");
  });

  it("warns at ten seconds, ends the round with its full length, and rests", () => {
    let s = R.advance(R.startClock(plan, T0), T0 + 10 * S).state;
    const warn = R.advance(s, T0 + (10 + 110) * S);
    assert.deepEqual(types(warn.events), ["warn"]);
    const end = R.advance(warn.state, T0 + (10 + 120) * S);
    assert.deepEqual(types(end.events), ["end", "rest"]);
    const round = end.events[0].round;
    assert.equal(round.seconds, 120);
    assert.equal(round.mode, "bag");
    assert.equal(round.card, "range");
    assert.equal(round.started, "17:00");
    assert.equal(round.date, TODAY);
    s = end.state;
    // The rest previews the next round, holder line and all.
    const rest = R.reading(s, T0 + 140 * S);
    assert.equal(rest.phase, "rest");
    assert.equal(rest.next.focus, "jab-cross");
    assert.equal(rest.next.holder, "call 1-2");
    assert.equal(rest.between, "walk");
  });

  it("walks every phase a locked phone slept through, and logs each round", () => {
    const s = R.startClock(plan, T0);
    const total = 10 + 3 * 120 + 2 * 60;
    const { state, events } = R.advance(s, T0 + (total + 5) * S);
    assert.equal(state.phase, "done");
    const ends = events.filter((e) => e.type === "end");
    assert.deepEqual(ends.map((e) => e.round.seconds), [120, 120, 120]);
    assert.deepEqual(ends.map((e) => e.round.key), ["" + T0 + ":1", "" + T0 + ":2", "" + T0 + ":3"]);
    assert.equal(types(events).at(-1), "done");
  });

  it("a pause stops the clock and the round counts only what ran", () => {
    let s = R.advance(R.startClock(plan, T0), T0 + 10 * S).state;
    s = R.toggle(s, T0 + 40 * S).state; // 30 s in, paused
    assert.equal(s.paused, true);
    assert.equal(R.advance(s, T0 + 4000 * S).events.length, 0);
    s = R.toggle(s, T0 + 100 * S).state; // back on after a minute
    const { events } = R.advance(s, T0 + 190 * S);
    assert.equal(events.find((e) => e.type === "end").round.seconds, 120);
  });

  it("skip ends a round early with what it got to, then rests", () => {
    const s = R.advance(R.startClock(plan, T0), T0 + 10 * S).state;
    const { state, events } = R.skip(s, T0 + 55 * S);
    assert.equal(events.find((e) => e.type === "end").round.seconds, 45);
    assert.equal(state.phase, "rest");
    const next = R.skip(state, T0 + 60 * S);
    assert.equal(next.state.phase, "round");
    assert.equal(next.state.n, 2);
  });

  it("stop logs a round only once it was long enough to be one", () => {
    const s = R.advance(R.startClock(plan, T0), T0 + 10 * S).state;
    assert.equal(R.stop(s, T0 + 20 * S).events.filter((e) => e.type === "end").length, 0);
    const kept = R.stop(s, T0 + 50 * S);
    assert.equal(kept.events.find((e) => e.type === "end").round.seconds, 40);
    assert.equal(kept.state.phase, "done");
  });

  it("reports each warning once, however often it is asked", () => {
    let s = R.advance(R.startClock(plan, T0), T0 + 10 * S).state;
    let warns = 0;
    for (let t = 100; t <= 125; t += 0.2) {
      const step = R.advance(s, T0 + t * S);
      warns += step.events.filter((e) => e.type === "warn").length;
      s = step.state;
    }
    assert.equal(warns, 1);
  });

  it("a split card beeps at every change inside a round, not at the bell", () => {
    const split = R.planOf({ mode: "bag", card: { ...card, round: [], every: "go", split: [20, 10] } });
    const s = R.advance(R.startClock(split, T0), T0 + 10 * S).state;
    const { events } = R.advance(s, T0 + 130 * S);
    // 20, 30, 50, 60, 80, 90, 110 -- seven edges, and 120 is the bell.
    assert.equal(events.filter((e) => e.type === "split").length, 7);
    assert.deepEqual(R.segmentAt([20, 10], 25 * S), { index: 1, left: 5 * S });
  });

  it("no rest means the next bell is the end of the last round", () => {
    const tight = R.planOf({ mode: "rope", card: null, timing: { rounds: 2, round_s: 60, rest_s: 0 } });
    const { events } = R.advance(R.startClock(tight, T0), T0 + (10 + 60) * S);
    assert.deepEqual(types(events), ["start", "warn", "end", "start"]);
  });

  it("a card run longer than it is written shows `every` for the extra rounds", () => {
    const long = R.planOf({ mode: "bag", card, timing: { rounds: 5, round_s: 60, rest_s: 30 } });
    assert.deepEqual(long.focus, ["jab only", "jab-cross", "free", null, null]);
  });

  it("is saved while it runs and binned once it is stale or done", () => {
    const s = R.startClock(plan, T0);
    R.saveClock(s);
    assert.equal(R.loadClock(T0 + 60 * S).id, s.id);
    assert.equal(R.loadClock(T0 + 4 * 3600 * S), null);
    R.saveClock({ ...s, phase: "done" });
    assert.equal(R.loadClock(T0), null);
  });
});

describe("the draft", () => {
  const round = (n, date = TODAY, extra = {}) => ({
    key: `k:${n}`, date, mode: "mitts", seconds: 120, planned: 120, started: "17:00",
    startedAt: T0 + n * 180 * S, endedAt: T0 + n * 180 * S + 120 * S, source: "clock", ...extra,
  });

  it("logs a round once, however many times it is re-emitted", () => {
    assert.equal(R.addRound(round(1), TODAY), true);
    assert.equal(R.addRound(round(1), TODAY), false);
    assert.equal(R.roundsOn(TODAY).length, 1);
  });

  it("keeps yesterday's and bins anything older", () => {
    // Each added on its own day, as the clock would: by the 18th, the 16th
    // is two days old and goes, and the 17th is yesterday and stays.
    R.addRound(round(2, "2026-11-16"), "2026-11-16");
    R.addRound(round(1, "2026-11-17"), "2026-11-17");
    R.addRound(round(3), TODAY);
    assert.deepEqual(R.draftDays(TODAY), ["2026-11-17", TODAY]);
    R.clearRounds(TODAY, TODAY);
    assert.deepEqual(R.draftDays(TODAY), ["2026-11-17"]);
  });

  it("posts what a RoundEntry takes and nothing else", () => {
    assert.deepEqual(R.roundEntry(round(1, TODAY, { card: "range" })), {
      mode: "mitts", seconds: 120, source: "clock", planned: 120, started: "17:00", card: "range",
    });
  });

  it("offers the clock's span as start and minutes", () => {
    assert.deepEqual(R.clockSpan([round(0), round(1), round(2)]), { started: "17:00", minutes: 8 });
    assert.equal(R.clockSpan([{ ...round(0), source: "typed" }]), null);
  });

  it("says a run of rounds short", () => {
    const rows = [round(1), round(2), { ...round(3), seconds: 70 }, { ...round(4), mode: "bag", planned: 180, seconds: 180 }];
    assert.equal(R.summary(rows), "mitts 2 × 2:00 · mitts 1 × 1:10 · bag 1 × 3:00");
  });

  it("types rounds as their length, and says so", () => {
    assert.deepEqual(R.typedEntries([{ mode: "bag", count: 2, round_s: 180 }, { mode: "shadow", count: 1, round_s: null }]), [
      { mode: "bag", seconds: 180, planned: 180, source: "typed" },
      { mode: "bag", seconds: 180, planned: 180, source: "typed" },
    ]);
  });

  it("reads a spar card's rounds off the clock's spar rounds", () => {
    const spar = [1, 2, 3].map((n) => ({ ...round(n), mode: "spar" }));
    assert.deepEqual(R.sparFromClock(spar), { rounds: 3, round_s: 120 });
    assert.equal(R.sparFromClock([round(1)]), null);
  });
});

describe("the week", () => {
  const boxing = {
    rounds_by_day: { "2026-11-14": { bag: 9 }, "2026-11-16": { mitts: 6 }, "2026-11-17": { shadow: 3 } },
    spar_days: ["2026-11-14", "2026-11-16"],
    spar_max: 3,
  };

  it("starts on Sunday, the camp's week", () => {
    assert.equal(R.weekStart(TODAY), "2026-11-15");
    assert.equal(R.weekStart("2026-11-15"), "2026-11-15");
  });

  it("adds the queue and the draft to the laptop's count, and leaves last week out", () => {
    const queued = [{ date: TODAY, kind: "boxing", rounds: [{ mode: "bag" }, { mode: "bag" }] }];
    const draft = [{ date: TODAY, mode: "mitts" }];
    const w = R.week(boxing, queued, draft, TODAY);
    assert.equal(w.counts.bag, 2);
    assert.equal(w.counts.mitts, 7);
    assert.equal(w.counts.shadow, 3);
    assert.equal(w.punching, 12);
    assert.deepEqual(w.spars, ["2026-11-16"]);
  });

  it("sees two days running, and over the club's three", () => {
    const queued = [
      { date: "2026-11-17", kind: "sparring", focus: "sparring.full" },
      { date: TODAY, kind: "sparring" },
      { date: "2026-11-19", kind: "sparring", spars: [{}] },
    ];
    const w = R.week(boxing, queued, [], "2026-11-19");
    assert.deepEqual(w.spars, ["2026-11-16", "2026-11-17", TODAY, "2026-11-19"]);
    assert.equal(w.over, true);
    assert.deepEqual(w.running, ["2026-11-17", TODAY, "2026-11-19"]);
  });

  it("a touch spar is not a spar", () => {
    const w = R.week({ spar_days: [] }, [{ date: TODAY, kind: "sparring", focus: "sparring.touch" }], [], TODAY);
    assert.deepEqual(w.spars, []);
  });

  it("knows yesterday was a spar from the laptop or from the queue", () => {
    assert.equal(R.sparredYesterday(boxing, [], "2026-11-17"), true);
    assert.equal(R.sparredYesterday(boxing, [], TODAY), false);
    assert.equal(R.sparredYesterday(boxing, [{ date: "2026-11-17", kind: "sparring" }], TODAY), true);
  });
});

describe("the spar card", () => {
  const full = {
    ...R.blankSpar(), opponent: " Sam ", strength: 3, rounds: 3, round_s: 120, offense: 4,
    defense: 3, cardio: 2, head: "1-2",
  };

  it("names what is missing", () => {
    assert.deepEqual(R.sparEntry({ ...R.blankSpar(), strength: 3 }).missing,
      ["rounds", "round_s", "offense", "defense", "cardio", "head"]);
    assert.deepEqual(R.sparEntry({ ...full, film: "youtube" }).missing, ["film"]);
  });

  it("drops empty optional boxes and trims the name", () => {
    const { entry } = R.sparEntry(full);
    assert.equal(entry.opponent, "Sam");
    assert.equal("film" in entry, false);
    assert.equal("note" in entry, false);
    assert.equal(entry.rounds_source, "typed");
  });

  it("an untouched card is no card", () => {
    assert.equal(R.sparTouched(R.blankSpar()), false);
    assert.equal(R.sparTouched({ ...R.blankSpar(), cardio: 2 }), true);
  });

  it("checks a film link the way the server does", () => {
    assert.equal(R.filmOk(""), true);
    assert.equal(R.filmOk("https://youtu.be/abc123"), true);
    assert.equal(R.filmOk("youtu.be/abc123"), false);
    assert.equal(R.filmOk("https://a b"), false);
  });
});

describe("the morning after a spar", () => {
  const groups = [
    ["sick", [[null, "cough", "cough"], [null, "headache", "headache"]]],
    ["body & head", [[null, "sore", "sore"], [null, "neck", "neck"]]],
  ];

  it("lifts headache and neck to the top under a heading that says why", () => {
    const lifted = sparFirst(groups, true);
    assert.equal(lifted[0][0], "after yesterday's spar");
    assert.deepEqual(lifted[0][1].map(([, v]) => v), ["headache", "neck"]);
    assert.deepEqual(lifted.slice(1).flatMap(([, rows]) => rows.map(([, v]) => v)), ["cough", "sore"]);
  });

  it("leaves the rows alone on any other day", () => {
    assert.equal(sparFirst(groups, false), groups);
  });
});
