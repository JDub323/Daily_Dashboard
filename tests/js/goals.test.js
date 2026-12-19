// The goals board's row words.
//
// The panel draws DOM and there is no document under `node --test`; these are
// the pure helpers it draws with, and the part worth holding still is the
// figure — 182.4 → 181.0, not 182.4 → 181, and a 5k in m:ss.

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { clock, figure, shortDate, stateClass, stateLabel, tally } from "../../web/app/goals.js";

const number = (extra) => ({ kind: "number", source: "manual", unit: "", time: false, ...extra });

describe("figure", () => {
  it("shows a weight to one decimal everywhere when any number has one", () => {
    const goal = number({ source: "weight7d", start: 182.9, target: 181, current: 182.4, by: "2027-01-10", unit: "lb" });
    assert.equal(figure(goal), "182.4 → 181.0 lb by Jan 10");
  });

  it("shows a 5k time as m:ss and the start before there is a run", () => {
    const goal = number({ source: "best5k", target: 1200, current: 1290.4, by: "2027-01-10", time: true });
    assert.equal(figure(goal), "21:30 → 20:00 by Jan 10");
    assert.equal(figure({ ...goal, current: null }), "— → 20:00 by Jan 10");
  });

  it("says a weekly figure is this week's", () => {
    const goal = number({ source: "miles_week", target: 15, current: 3.1, by: "2027-01-10", unit: "mi" });
    assert.equal(figure(goal), "3.1 → 15.0 mi this week");
  });

  it("falls back to the start for a manual goal nothing has been typed for", () => {
    assert.equal(figure(number({ start: 0, target: 9, unit: "h", by: "2027-01-10" })), "0 → 9 h by Jan 10");
    assert.equal(figure(number({ target: null, by: null })), "— → ?");
  });

  it("counts steps and names the next one", () => {
    const steps = [{ text: "a", done: true }, { text: "b", done: false, by: "2026-12-23" }];
    const goal = { kind: "steps", steps, next: steps[1], by: "2027-01-01" };
    assert.equal(figure(goal), "1/2 steps · next: b by Dec 23");
    assert.equal(figure({ ...goal, next: { text: "b", by: null } }), "1/2 steps · next: b");
    assert.equal(figure({ kind: "steps", steps: [], next: null, by: null }), "no steps");
  });

  it("gives a decision its date and option count, or the choice", () => {
    const goal = { kind: "decision", options: ["a", "b", "c"], by: "2026-12-27", choice: null };
    assert.equal(figure(goal), "decide by Dec 27 · 3 options");
    assert.equal(figure({ ...goal, choice: "b" }), "chose: b");
  });
});

describe("state", () => {
  it("spells out what an unclear goal needs, in the alarm colour", () => {
    const goal = { state: "unclear", missing: ["a target", "a by-date"] };
    assert.equal(stateLabel(goal), "unclear: needs a target, a by-date");
    assert.equal(stateClass(goal), "bad");
  });

  it("names the other states", () => {
    assert.equal(stateLabel({ state: "on_track", missing: [] }), "on track");
    assert.equal(stateClass({ state: "done" }), "gold");
    assert.equal(stateClass({ state: "behind" }), "goal-behind");
  });

  it("tallies the states worth a look", () => {
    const goals = ["unclear", "unclear", "on_track", "done", "behind"].map((state) => ({ state }));
    assert.equal(tally(goals), "2 unclear · 1 behind · 1 done");
    assert.equal(tally([{ state: "on_track" }]), "");
  });
});

describe("words", () => {
  it("formats dates and clocks without a timezone", () => {
    assert.equal(shortDate("2027-01-10"), "Jan 10");
    assert.equal(clock(1200), "20:00");
    assert.equal(clock(65.6), "1:06");
  });
});
