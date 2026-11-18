// The fast ways onto the eat tab: the jug, a plate's numbers, its modifiers.

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { jugBody, jugWords } from "../../web/m/plates.js";

const JUG = { oz: 36, amount: 3 };

describe("the jug", () => {
  // 14:07 on Wednesday 2026-11-18.
  const now = new Date(2026, 10, 18, 14, 7);

  it("is plain water at the jug's amount", () => {
    const body = jugBody(JUG, 14, now);
    assert.deepEqual(body.tags, []);
    assert.equal(body.name, null);
    assert.equal(body.amount, 3);
  });

  it("carries the minute when the hour bar is on now", () => {
    assert.deepEqual(jugBody(JUG, 14, now), {
      date: "2026-11-18", hour: 14, minute: 7, tags: [], name: null, amount: 3,
    });
  });

  it("is the hour alone when the bar was scrolled back", () => {
    const body = jugBody(JUG, 11, now);
    assert.equal(body.hour, 11);
    assert.equal(body.date, "2026-11-18");
    assert.ok(!("minute" in body), "a remembered hour has no minute");
  });

  it("files an hour later than now under yesterday", () => {
    // Half past midnight, scrolled back to 10pm: last night's jug.
    const late = new Date(2026, 10, 19, 0, 30);
    assert.equal(jugBody(JUG, 22, late).date, "2026-11-18");
  });

  it("names its size without a stray decimal", () => {
    assert.equal(jugWords(JUG), "36 oz");
    assert.equal(jugWords({ oz: 16.9, amount: 1.41 }), "16.9 oz");
  });
});
