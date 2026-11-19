// The fast ways onto the eat tab: the jug, a plate's numbers, its modifiers.

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  addOnMatches, hasMod, itemLine, jugBody, jugWords, macroLine, mealMacros, modChips, moreMods,
  newAddOn, numberIn, timeBody, toggleMod, total, withItemEdits,
} from "../../web/m/plates.js";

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

const it_ = (name, kcal, protein, carbs, fat, source = "estimate", confidence = 0.6) =>
  ({ name, grams: 100, kcal, protein, carbs, fat, source, confidence });

const SALAD = [it_("spinach", 20, 2, 3, 0), it_("chicken breast", 600, 110, 0, 14), it_("ranch", 140, 0, 2, 15)];
const MENU = [
  {
    slug: "chicken_salad", label: "chicken salad", live: true, count: 3, items: SALAD,
    mods: [
      { kind: "drop", target: "ranch", label: "no ranch", uses: 3 },
      { kind: "add", target: "sweet_potato", label: "+ sweet potato", uses: 1 },
    ],
  },
  { slug: "sweet_potato", label: "sweet potato", live: false, count: 0, items: [it_("sweet potato", 180, 4, 41, 0)] },
  { slug: "doughnut", label: "doughnut", live: false, count: 0, items: [] },
];

describe("a plate's modifiers", () => {
  it("toggles one on and off", () => {
    const ranch = { kind: "drop", target: "ranch" };
    const on = toggleMod([], ranch);
    assert.ok(hasMod(on, ranch));
    assert.deepEqual(toggleMod(on, ranch), []);
  });

  it("shows the plate's top chips, and keeps one that is on", () => {
    const chips = modChips(MENU, "chicken_salad", [{ kind: "add", target: "doughnut", label: "a doughnut" }], 1);
    assert.deepEqual(chips.map((c) => c.text), ["no ranch", "+ a doughnut"]);
  });

  it("puts every other item behind more, once", () => {
    const shown = modChips(MENU, "chicken_salad", [], 1);
    assert.deepEqual(moreMods(MENU, "chicken_salad", shown).map((c) => c.text),
      ["+ sweet potato", "no spinach", "no chicken breast"]);
  });

  it("finds an add-on by its words, never the plate itself", () => {
    assert.deepEqual(addOnMatches(MENU, "sw", "chicken_salad").map((c) => c.mod.target), ["sweet_potato"]);
    assert.deepEqual(addOnMatches(MENU, "chick", "chicken_salad"), []);
  });

  it("makes a base-plate add-on from new words", () => {
    assert.deepEqual(newAddOn(" A Doughnut "), { kind: "add", target: "a_doughnut", label: "A Doughnut" });
    assert.equal(newAddOn("!!"), null);
  });
});

describe("a plate's numbers", () => {
  it("adds up, at the trust of its least-trusted item", () => {
    const sum = total([it_("a", 100, 10, 10, 5, "typed", null), it_("b", 50, 1, 1, 1, "label", null)]);
    assert.deepEqual(sum, { kcal: 150, protein: 11, carbs: 11, fat: 6, partial: false, source: "label", confidence: null });
  });

  it("is the plate less what was dropped plus what was added", () => {
    const got = mealMacros(MENU, {
      preset: "chicken_salad",
      mods: [{ kind: "drop", target: "ranch" }, { kind: "add", target: "sweet_potato" }],
    });
    assert.equal(got.kcal, 800);
    assert.equal(got.partial, false);
  });

  it("is a floor when an add-on has no numbers", () => {
    const got = mealMacros(MENU, { preset: "chicken_salad", mods: [{ kind: "add", target: "doughnut" }] });
    assert.equal(got.partial, true);
    assert.equal(macroLine(got), "≥ 760 kcal · 112p 5c 29f · est");
  });

  it("is nothing for a plate nobody has numbers for", () => {
    assert.equal(mealMacros(MENU, { preset: "burger" }), null);
    assert.equal(macroLine(null), null);
  });

  it("prints an item", () => {
    assert.equal(itemLine(it_("spinach", 20, 2, 3, 0)), "100 g · 20 kcal · 2p 3c 0f");
  });
});

describe("a correction not sent yet", () => {
  const edit = (body, path = "/api/plate/item") => ({ path, body: { date: "2026-11-18", ...body } });

  it("is this phone's number already", () => {
    const menu = withItemEdits(MENU, [edit({ plate: "chicken_salad", name: "chicken breast", kcal: 840, protein: 158, carbs: 0, fat: 18 })]);
    const salad = menu.find((m) => m.slug === "chicken_salad");
    assert.equal(salad.items[1].kcal, 840);
    assert.equal(salad.items[1].source, "typed");
    assert.equal(salad.macros.kcal, 1000);
    assert.equal(MENU[0].items[1].kcal, 600, "the laptop's menu is not touched");
  });

  it("renames in place and deletes", () => {
    const menu = withItemEdits(MENU, [
      edit({ plate: "chicken_salad", name: "ranch dressing", was: "ranch", kcal: 140 }),
      edit({ plate: "chicken_salad", name: "spinach" }, "/api/plate/item/delete"),
    ]);
    assert.deepEqual(menu[0].items.map((i) => i.name), ["chicken breast", "ranch dressing"]);
  });

  it("gives a borrowing variation its own copy, as the laptop does", () => {
    const variation = { slug: "chicken_salad.extra", label: "extra", parent: "chicken_salad", items: SALAD, borrowed: true };
    const menu = withItemEdits([...MENU, variation], [edit({ plate: "chicken_salad.extra", name: "chicken breast", kcal: 900 })]);
    assert.equal(menu.find((m) => m.slug === "chicken_salad.extra").items[1].kcal, 900);
    assert.equal(menu.find((m) => m.slug === "chicken_salad").items[1].kcal, 600);
  });

  it("reads a number box", () => {
    assert.equal(numberIn("", 500), null);
    assert.equal(numberIn(" 12.5 ", 500), 12.5);
    assert.equal(numberIn("abc", 500), undefined);
    assert.equal(numberIn("900", 500), undefined);
  });
});

describe("the when of a one-tap entry", () => {
  it("is to the minute on the hour it is now, the hour alone otherwise", () => {
    const now = new Date(2026, 10, 18, 13, 20);
    assert.deepEqual(timeBody(13, now), { date: "2026-11-18", hour: 13, minute: 20 });
    assert.deepEqual(timeBody(12, now), { date: "2026-11-18", hour: 12 });
    assert.deepEqual(timeBody(21, now), { date: "2026-11-17", hour: 21 });
  });
});
