// The break's two required tasks, and the quota strip's placed half.
//
// Both are pure: `breakTasks` runs inside `dayTasks` off a state object, and
// `readQuota` off a quota and the week's events. Neither needs a document.

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { dayTasks, required } from "../../web/app/day.js";
import { duration, matches, milesInput, parseMiles, readQuota, runMiles } from "../../web/app/quotas.js";

const RULES = {
  starts: "2026-12-21",
  ends: "2027-01-10",
  bed_by: "23:00",
  up_by: "07:30",
  bed_exempt: ["2026-12-31"],
};

/** Just enough of a `DashboardState` for `dayTasks`, with a check-in. */
function state(date, readiness, rules = RULES) {
  return {
    date,
    math: { mode: "compute", problem: null, status: "open" },
    tricks: { status: "open", enabled: false },
    theorems: { recalled: null, enabled: false },
    chess: { status: "open" },
    word: null,
    spelling: { status: "open", enabled: false },
    health: {
      series: [], readiness_today: readiness, meals_today: [], sessions_today: [], plan: null,
      feel: { pings: [] },
    },
    break_rules: rules,
  };
}

const task = (s, id) => dayTasks(s).find((t) => t.id === id);

describe("bed and up over the break", () => {
  it("are required, and done off the check-in's clock", () => {
    const s = state("2026-12-22", { bed: "22:45", woke: "07:15" });
    const core = required(dayTasks(s)).map((t) => t.id);
    assert.ok(core.includes("bed") && core.includes("up"));
    assert.equal(task(s, "bed").label, "in bed by 11");
    assert.equal(task(s, "up").label, "up by 7:30");
    assert.equal(task(s, "bed").done, true);
    assert.equal(task(s, "up").done, true);
  });

  it("count the minute itself as on time", () => {
    const s = state("2026-12-22", { bed: "23:00", woke: "07:30" });
    assert.equal(task(s, "bed").done, true);
    assert.equal(task(s, "up").done, true);
  });

  it("are late a minute after", () => {
    const s = state("2026-12-22", { bed: "23:01", woke: "07:31" });
    assert.equal(task(s, "bed").done, false);
    assert.equal(task(s, "up").done, false);
  });

  it("read a bed time after midnight as late, not early", () => {
    // `00:30` sorts before `23:00` as a string: the case the rule exists for.
    assert.equal(task(state("2026-12-22", { bed: "00:30", woke: "07:00" }), "bed").done, false);
    assert.equal(task(state("2026-12-22", { bed: "03:10", woke: "07:00" }), "bed").done, false);
  });

  it("are not done before the check-in", () => {
    const s = state("2026-12-22", null);
    assert.equal(task(s, "bed").done, false);
    assert.equal(task(s, "up").done, false);
  });

  it("exist on both edges of the window and not a day past them", () => {
    assert.ok(task(state("2026-12-21", null), "bed"));
    assert.ok(task(state("2027-01-10", null), "up"));
    for (const date of ["2026-12-20", "2027-01-11", "2026-09-23"]) {
      const ids = dayTasks(state(date, { bed: "22:00", woke: "07:00" })).map((t) => t.id);
      assert.ok(!ids.includes("bed") && !ids.includes("up"), date);
    }
  });

  it("do not exist with no [break] at all", () => {
    const ids = dayTasks(state("2026-12-22", null, null)).map((t) => t.id);
    assert.ok(!ids.includes("bed") && !ids.includes("up"));
  });

  it("drop the bed task the morning after an exempt night, and keep up", () => {
    // New Year's Eve is the night of 12-31; its bed time is on 01-01's check-in.
    const ids = dayTasks(state("2027-01-01", { bed: "01:30", woke: "07:00" })).map((t) => t.id);
    assert.ok(!ids.includes("bed"));
    assert.ok(ids.includes("up"));
    // The evening itself is an ordinary bed task (the night of 12-30).
    assert.ok(task(state("2026-12-31", null), "bed"));
  });
});

describe("quota keywords", () => {
  it("match a word that starts with a keyword, case folded", () => {
    assert.ok(matches("Lift — legs", ["lift"]));
    assert.ok(matches("lifting w/ Sam", ["lift"]));
    assert.ok(matches("Gym", ["lift", "gym"]));
    assert.ok(matches("Math: ch. 3", ["math"]));
  });

  it("do not match inside a word", () => {
    assert.ok(!matches("brunch", ["run"]));
    assert.ok(!matches("shoplift", ["lift"]));
  });
});

describe("a quota read against the week", () => {
  const today = "2026-12-23";
  const lift = { key: "lift", done: 1, target: 3, keywords: ["lift", "gym"], placed_counts: "events" };
  const events = [
    { date: "2026-12-21", start: "09:00", end: "10:00", title: "lift" },     // past
    { date: "2026-12-23", start: "17:00", end: "18:00", title: "Gym" },      // today
    { date: "2026-12-25", start: null, end: null, title: "lift (am)" },      // ahead
    { date: "2026-12-24", start: "10:00", end: "11:30", title: "math" },
    { date: "2026-12-26", start: "08:00", end: "08:45", title: "run 5k" },
  ];

  it("counts every placed event, and only today onward as still to come", () => {
    const read = readQuota(lift, events, today);
    assert.equal(read.onCal, 3);
    assert.equal(read.ahead, 2);
    assert.equal(read.short, false); // 1 done + 2 ahead = 3
  });

  it("goes short when done plus what is ahead cannot reach it", () => {
    assert.equal(readQuota({ ...lift, done: 0 }, events, today).short, true);
  });

  it("counts math by the minutes placed", () => {
    const math = { key: "math", done: 45, target: 120, keywords: ["math"], placed_counts: "minutes" };
    const read = readQuota(math, events, today);
    assert.equal(read.ahead, 90);
    assert.equal(read.short, false);
    assert.equal(readQuota({ ...math, done: 20 }, events, today).short, true);
  });

  it("never alarms on miles", () => {
    const miles = { key: "miles", done: 0, target: 15, keywords: ["run"], placed_counts: "never" };
    const read = readQuota(miles, events, today);
    assert.equal(read.onCal, 1);
    assert.equal(read.short, false);
  });
});

describe("the miles card's runs", () => {
  const treadmill = { watch_mi: 1.7, override_mi: null, seconds: 1411 };

  it("counts the typed figure over the watch's, and says nothing where neither is", () => {
    assert.equal(runMiles(treadmill), 1.7);
    assert.equal(runMiles({ ...treadmill, override_mi: 2.5 }), 2.5);
    assert.equal(runMiles({ ...treadmill, override_mi: 0 }), 0);
    assert.equal(runMiles({ watch_mi: null, override_mi: null }), null);
  });

  it("prefills the input without trailing zeros", () => {
    assert.equal(milesInput(treadmill), "1.7");
    assert.equal(milesInput({ ...treadmill, override_mi: 2 }), "2");
    assert.equal(milesInput({ watch_mi: null, override_mi: null }), "");
  });

  it("draws the timer as a clock", () => {
    assert.equal(duration(1411), "23:31");
    assert.equal(duration(3725), "1:02:05");
    assert.equal(duration(59), "0:59");
  });

  it("takes only a distance a run could have", () => {
    assert.equal(parseMiles(" 2.5 "), 2.5);
    assert.equal(parseMiles("0"), 0);
    for (const bad of ["", "  ", "abc", "-1", "301", null]) assert.equal(parseMiles(bad), null);
  });
});
