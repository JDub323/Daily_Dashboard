// The boxes under a workout's lifts.
//
// What matters is that numbers typed between sets survive until the session
// is logged, and that what goes up is something that can be read back: a row
// left empty is skipped, a row half-filled is refused rather than guessed at.
//
// `localStorage` is stubbed before the import, as in `mheld.test.js`.

import assert from "node:assert/strict";
import { beforeEach, describe, it } from "node:test";

const store = new Map();
let storageThrows = false;
globalThis.localStorage = {
  getItem: (k) => (store.has(k) ? store.get(k) : null),
  setItem: (k, v) => {
    if (storageThrows) throw new Error("quota");
    store.set(k, v);
  },
  removeItem: (k) => store.delete(k),
};

const {
  asWritten, canFill, clearLiftDraft, doneLine, liftDraft, lastLine, liftEntries, setLiftDraft,
} = await import("../../web/m/lifts.js");

const TODAY = "2026-11-02";
const KEY = `${TODAY}:POW`;

const squat = {
  name: "Back squat", lift: "back_squat", measure: "load",
  target: { sets: 3, reps: 5, seconds: null, weight: 180 },
};
const pullup = {
  name: "Pull-up", lift: "pullup", measure: "load",
  target: { sets: 3, reps: 5, seconds: null, weight: null },
};
const lever = {
  name: "Front lever", lift: "front_lever", measure: "hold",
  target: { sets: 4, reps: null, seconds: null, weight: null },
};
const nordic = { name: "Nordic", lift: "nordic", measure: "reps", target: { sets: 2, reps: 4 } };
const warmup = { name: "Baseball dynamics" };

beforeEach(() => {
  store.clear();
  storageThrows = false;
});

describe("the draft", () => {
  it("keeps what was typed for today's block, across a reload", () => {
    setLiftDraft(KEY, TODAY, { back_squat: { weight: "180", sets: "3" } });
    assert.deepEqual(liftDraft(KEY, TODAY), { back_squat: { weight: "180", sets: "3" } });
  });

  it("does not offer yesterday's half-typed workout under today's heading", () => {
    setLiftDraft("2026-11-01:POW", "2026-11-01", { back_squat: { sets: "3" } });
    assert.deepEqual(liftDraft("2026-11-01:POW", TODAY), {});
    // ...and the next write today bins it.
    setLiftDraft(KEY, TODAY, { ohp: { sets: "2" } });
    assert.deepEqual(Object.keys(JSON.parse(store.get("dashboard.m.lifts"))), [KEY]);
  });

  it("is cleared by the log, and a full storage is shrugged off", () => {
    setLiftDraft(KEY, TODAY, { back_squat: { sets: "3" } });
    clearLiftDraft(KEY, TODAY);
    assert.deepEqual(liftDraft(KEY, TODAY), {});
    storageThrows = true;
    assert.doesNotThrow(() => setLiftDraft(KEY, TODAY, { back_squat: { sets: "3" } }));
  });
});

describe("as written", () => {
  it("fills only the exact parts of a target", () => {
    assert.deepEqual(asWritten(squat), { weight: "180", sets: "3", reps: "5" });
    // "RPE 7" is not a weight: sets and reps, and the belt is yours to say.
    assert.deepEqual(asWritten(pullup), { sets: "3", reps: "5" });
    // "8-10 s" is not a number of seconds.
    assert.deepEqual(asWritten(lever), { sets: "4" });
    assert.equal(canFill(warmup), false);
  });
});

describe("liftEntries", () => {
  const rows = [warmup, squat, pullup, lever, nordic];

  it("skips the rows left empty and posts the rest as numbers", () => {
    const { lifts, bad } = liftEntries(rows, {
      back_squat: { weight: "182.5", sets: "3", reps: "5" },
      pullup: { weight: "", sets: "3", reps: "5" },
      nordic: { sets: "2", reps: "4" },
    });
    assert.deepEqual(bad, []);
    assert.deepEqual(lifts, [
      { lift: "back_squat", weight: 182.5, sets: 3, reps: 5 },
      // No weight is bodyweight, not a missing answer.
      { lift: "pullup", sets: 3, reps: 5 },
      { lift: "nordic", sets: 2, reps: 4 },
    ]);
  });

  it("refuses a row half-filled rather than guessing the rest", () => {
    const { lifts, bad } = liftEntries(rows, {
      back_squat: { weight: "180", sets: "3" },
      front_lever: { seconds: "8", sets: "4" },
    });
    assert.deepEqual(bad, ["back_squat"]);
    assert.deepEqual(lifts, [{ lift: "front_lever", seconds: 8, sets: 4 }]);
  });

  it("refuses a number no set could be", () => {
    assert.deepEqual(liftEntries([squat], { back_squat: { sets: "2.5", reps: "5" } }).bad,
      ["back_squat"]);
    assert.deepEqual(liftEntries([squat], { back_squat: { sets: "3", reps: "five" } }).bad,
      ["back_squat"]);
  });
});

describe("the lines", () => {
  it("prints a lift, a hold and a bodyweight row short", () => {
    assert.equal(doneLine({ weight: 145, sets: 4, reps: 3 }), "145 × 4×3");
    assert.equal(doneLine({ seconds: 20, sets: 2 }), "20 s × 2");
    assert.equal(doneLine({ sets: 2, reps: 4 }), "2×4");
  });

  it("says when last time was", () => {
    assert.equal(
      lastLine({ date: "2026-10-26", weight: 90, sets: 4, reps: 3 }),
      "last 10/26 · 90 × 4×3",
    );
    assert.equal(lastLine(undefined), "");
  });
});
