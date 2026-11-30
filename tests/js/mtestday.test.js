// Test day's arithmetic on the phone: the change from the last result and the
// first, drawn the moment a number is typed, out of the cached days plus the
// queue. The server's Capacity hex is tests/test_testday.py.

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  asymmetry, delta, deltaWords, history, hoursSinceEating, parseValue, resultOn, testDayOn,
  withQueued,
} from "../../web/m/testday.js";

const day = (date, ...results) => ({
  date, sleep_h: null, fed_h: null, note: "",
  results: results.map(([test, part, value, unit]) => ({ test, part, value, unit })),
});

const DAYS = [
  day("2026-11-22", ["jump", "", 22, "in"], ["bridge", "left", 14, "reps"]),
  day("2026-11-29", ["jump", "", 23, "in"]),
];

describe("history", () => {
  it("reads the last result before the day and the first ever", () => {
    const { last, first } = history(DAYS, "jump", "", "in", "2026-12-06");
    assert.deepEqual(last, { date: "2026-11-29", value: 23 });
    assert.deepEqual(first, { date: "2026-11-22", value: 22 });
  });

  it("never counts the day being entered", () => {
    const { last } = history(DAYS, "jump", "", "in", "2026-11-29");
    assert.deepEqual(last, { date: "2026-11-22", value: 22 });
  });

  it("does not compare across a change of unit", () => {
    const { last } = history(DAYS, "jump", "", "cm", "2026-12-06");
    assert.equal(last, null);
  });
});

describe("delta", () => {
  it("says better or worse by the test's direction", () => {
    assert.equal(delta(24, 22, "higher").good, true);
    assert.equal(delta(24, 22, "lower").good, false);
    assert.equal(delta(22, 22, "higher").good, null);
  });

  it("words a change with a real minus sign and a percent", () => {
    assert.equal(deltaWords(delta(24, 20, "higher")), "+4 · +20%");
    assert.equal(deltaWords(delta(140, 150, "lower")), "−10 · −6.7%");
    assert.equal(deltaWords(delta(3, 0, "lower")), "+3");
    assert.equal(deltaWords(delta(5, 5, "higher")), "same");
  });
});

describe("withQueued", () => {
  it("folds a queued result onto its day without touching the cache", () => {
    const queued = [{ body: { date: "2026-12-06", results: [{ test: "jump", part: "", value: 24 }] } }];
    const days = withQueued(DAYS, queued);
    assert.equal(days.length, 3);
    assert.equal(resultOn(days, "2026-12-06", "jump").value, 24);
    assert.equal(resultOn(days, "2026-12-06", "jump").queued, true);
    assert.equal(DAYS.length, 2);
  });

  it("replaces a result, takes one back, and leaves unnamed conditions alone", () => {
    const base = [{ ...day("2026-11-29", ["jump", "", 23, "in"]), sleep_h: 7 }];
    const days = withQueued(base, [
      { body: { date: "2026-11-29", fed_h: 2, results: [{ test: "jump", part: "", value: null }] } },
    ]);
    assert.equal(resultOn(days, "2026-11-29", "jump"), null);
    assert.equal(days[0].sleep_h, 7);
    assert.equal(days[0].fed_h, 2);
    assert.equal(resultOn(base, "2026-11-29", "jump").value, 23);
  });
});

describe("the rest", () => {
  it("measures sides against the stronger one", () => {
    assert.equal(asymmetry(12, 16), 25);
    assert.equal(asymmetry(0, 0), null);
    assert.equal(asymmetry(12, null), null);
  });

  it("counts hours since the last meal eaten before now, to the quarter", () => {
    const now = new Date(2026, 10, 29, 15, 10);
    const meals = [{ hour: 8, minute: 0 }, { hour: 12, minute: 45 }, { hour: 19, minute: 0 }];
    assert.equal(hoursSinceEating(meals, now), 2.5);
    assert.equal(hoursSinceEating([], now), null);
  });

  it("reads a typed number, refusing a bad one and passing over an empty box", () => {
    assert.equal(parseValue(" 23,5 "), 23.5);
    assert.equal(parseValue(""), undefined);
    assert.equal(parseValue("abc"), null);
    assert.equal(parseValue("-1"), null);
    assert.equal(parseValue("17", 16), null);
  });

  it("puts the tab on the bar on testday.toml's weekday only", () => {
    assert.equal(testDayOn("2026-11-30", "monday"), true);
    assert.equal(testDayOn("2026-11-29", "monday"), false);
    assert.equal(testDayOn("2026-12-07", "monday"), true);
    assert.equal(testDayOn("2026-11-29", "sunday"), true);
  });

  it("keeps Saturday and Sunday until a panel has named a weekday", () => {
    assert.equal(testDayOn("2026-11-28", undefined), true);
    assert.equal(testDayOn("2026-11-29", null), true);
    assert.equal(testDayOn("2026-11-30", undefined), false);
    assert.equal(testDayOn("2026-11-30", "someday"), false);
  });
});
