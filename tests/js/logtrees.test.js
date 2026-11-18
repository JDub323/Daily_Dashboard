// The three trees, and the rules that hold them together.
//
// `logsteps.test.js` next door tests the *ladder* — which questions get asked
// and in what order. This file tests the level below that: what the answers to
// one question do to the answers offered by the next.
//
// Everything below shares a failure mode, which is why it is worth a separate
// file. None of it throws. A tag combination that misses its name row draws
// a perfectly good screen with one row fewer; a name that fills the wrong
// quality writes a plausible number; a path that keeps a stale leaf posts a
// body the server accepts. You would find each of them by noticing, weeks
// later, that a series looks wrong — and by then the rows are written and
// there is nothing to recompute them from.

import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  alreadyLogged,
  applicableSteps,
  BATHROOM_STEPS as BATHROOM,
  DRINK_STEPS as DRINKS,
  drinkNames,
  focusLabel,
  focusLevels,
  likelyMeals,
  mealFills,
  mealMatches,
  mealName,
  mealSlug,
  mealTree,
  MEAL_STEPS as MEALS,
  missingSteps,
  newMealSlug,
  prunedDraft,
  prunedTree,
  sameMeal,
  sessionFocus,
  sessionKind,
  SESSION_TREE,
  squareMeals,
  stepOptions,
} from "../../web/app/logs.js";

const values = (options) => options.map(([, value]) => value);

describe("the drink name row", () => {
  it("is not offered at all for a glass of water", () => {
    // The whole reason the step has a `when`. An untagged drink is water and
    // there is nothing to name — a row of no buttons would be a question
    // asked of every plain glass, which is most of them.
    const asked = applicableSteps(DRINKS, { tags: [] });
    assert.deepEqual(asked.map((s) => s.name), ["tags", "amount"]);
  });

  it("appears once the tags make a name possible", () => {
    const asked = applicableSteps(DRINKS, { tags: ["alcohol", "carbonated"] });
    assert.deepEqual(asked.map((s) => s.name), ["tags", "name", "amount"]);
    assert.deepEqual(values(stepOptions(asked[1], { tags: ["alcohol", "carbonated"] })), [
      "beer",
      "hard_seltzer",
    ]);
  });

  it("does not care what order the tags were tapped in", () => {
    // The bug this is here for: the table is keyed on a joined string, and the
    // phone hands over tags in tap order. Without the sort inside `drinkNames`
    // a beer tagged carbonated-then-alcohol would silently offer nothing, and
    // "nothing offered" is a legitimate state, so it would look like a
    // combination nobody had written a row for.
    assert.deepEqual(
      values(drinkNames(["carbonated", "alcohol"])),
      values(drinkNames(["alcohol", "carbonated"])),
    );
  });

  it("offers nothing for a combination nobody drinks", () => {
    assert.deepEqual(drinkNames(["milk", "alcohol", "electrolyte"]), []);
  });

  it("never holds up the commit button", () => {
    // `optional`. Not naming a drink is what most rows do, and a name row that
    // gated the write would make the fastest entry on the screen — tap a tag,
    // press log — impossible to finish without inventing a category.
    assert.deepEqual(
      missingSteps(DRINKS, { tags: ["alcohol", "carbonated"], amount: 1 }).map((s) => s.name),
      [],
    );
  });
});

// A menu as the laptop sends it (`HealthPanel.meal_menu`), cut down to what
// the phone reads. `hours` is thirty days of meals by hour.
const at = (hour, n = 1) => Object.assign(Array(24).fill(0), { [hour]: n });
const MENU = [
  { slug: "chicken_rice", label: "chicken + rice", parent: null, live: true, rank: 0,
    fills: { size: "large", quality: 5, flags: ["protein"] }, hours: at(12, 4), count: 9 },
  { slug: "chicken_rice.salsa", label: "salsa", parent: "chicken_rice", live: true, rank: 0,
    fills: { size: "large", quality: 4, flags: ["protein"] }, hours: at(19, 3), count: 3 },
  { slug: "chicken_rice.eggs", label: "eggs", parent: "chicken_rice", live: false, rank: 1,
    fills: null, hours: at(12), count: 1 },
  { slug: "scrambled_eggs", label: "loaded scrambled eggs", parent: null, live: true, rank: 1,
    fills: { size: "medium", quality: 4, flags: ["protein"] }, hours: at(9, 5), count: 12 },
  { slug: "apple", label: "apple", parent: null, live: false, rank: 2,
    fills: { size: "small", quality: 5, flags: ["snack"] }, hours: at(15, 2), count: 2 },
  { slug: "trail_mix", label: "trail mix", parent: null, live: true, rank: 3,
    fills: null, hours: at(21), count: 3 },
];

describe("the meal menu", () => {
  it("prints a variation under its parent's words", () => {
    assert.equal(mealName(MENU, "chicken_rice.salsa"), "chicken + rice · salsa");
    assert.equal(mealName(MENU, "scrambled_eggs"), "loaded scrambled eggs");
  });

  it("prints a name it has never heard of as the slug spelled out", () => {
    // A row from a phone whose menu is older than the meal. Something, not
    // nothing — and not a throw.
    assert.equal(mealName(MENU, "pad_thai"), "pad thai");
    assert.equal(mealName(MENU, "pad_thai.tofu"), "pad thai · tofu");
    assert.equal(mealName(MENU, null), null);
  });

  it("fills what the laptop learned, and nothing for a name it does not know", () => {
    assert.deepEqual(mealFills(MENU, "chicken_rice").flags, ["protein"]);
    assert.equal(mealFills(MENU, "sushi"), null);
  });

  it("draws only what is on the menu, in the laptop's order", () => {
    const tree = mealTree(MENU);
    assert.deepEqual(tree.map((root) => root.slug), ["chicken_rice", "scrambled_eggs", "trail_mix"]);
    // The one-off eggs variation is not drawn until it earns its place.
    assert.deepEqual(tree[0].children.map((kid) => kid.slug), ["chicken_rice.salsa"]);
  });

  it("draws a base meal that is off the menu when a variation is on it", () => {
    const menu = MENU.map((item) => (item.slug === "chicken_rice" ? { ...item, live: false } : item));
    assert.ok(mealTree(menu).some((root) => root.slug === "chicken_rice"));
  });

  it("offers what is usually eaten around the hour being logged", () => {
    assert.deepEqual(likelyMeals(MENU, 9).map((item) => item.slug), ["scrambled_eggs"]);
    assert.deepEqual(likelyMeals(MENU, 20).map((item) => item.slug),
      ["chicken_rice.salsa", "trail_mix"]);
    // Off-menu names are never offered, however often they were eaten then.
    assert.ok(!likelyMeals(MENU, 15).some((item) => item.slug === "apple"));
  });

  it("wraps the hour, so eleven at night sits beside one in the morning", () => {
    const late = [{ ...MENU[5], hours: at(23, 2) }];
    assert.equal(likelyMeals(late, 1).length, 1);
  });

  it("finds a name by any word of it, off the menu or not", () => {
    assert.deepEqual(mealMatches(MENU, "rice sal").map((item) => item.slug),
      ["chicken_rice.salsa"]);
    assert.ok(mealMatches(MENU, "app").some((item) => item.slug === "apple"));
    assert.deepEqual(mealMatches(MENU, "  "), []);
  });

  it("knows a name it already has by its words, not only its slug", () => {
    // The twin this exists to stop: typing the label of an old preset whose
    // slug is not the label's.
    assert.equal(sameMeal(MENU, "Loaded Scrambled Eggs")?.slug, "scrambled_eggs");
    assert.equal(sameMeal(MENU, "chicken rice")?.slug, "chicken_rice");
    assert.equal(sameMeal(MENU, "salsa", "chicken_rice")?.slug, "chicken_rice.salsa");
    assert.equal(sameMeal(MENU, "salsa"), null);
  });

  it("makes slugs the server takes", () => {
    assert.equal(mealSlug("Chicken + Rice!"), "chicken_rice");
    assert.equal(mealSlug("jalapeño poppers"), "jalapeno_poppers");
    assert.equal(newMealSlug("w/ salsa", "chicken_rice"), "chicken_rice.w_salsa");
    // A base meal needs two characters; a variation needs one.
    assert.equal(newMealSlug("x"), null);
    assert.equal(newMealSlug("x", "chicken_rice"), "chicken_rice.x");
    assert.equal(newMealSlug("!!!"), null);
    assert.ok(mealSlug("a".repeat(80)).length <= 30);
  });

  it("never holds up the commit button", () => {
    assert.deepEqual(
      missingSteps(MEALS, { size: "medium", quality: 3 }).map((s) => s.name),
      [],
    );
  });

  it("leaves size and quality as the only two required answers", () => {
    assert.deepEqual(missingSteps(MEALS, {}).map((s) => s.name), ["size", "quality"]);
  });
});

describe("counting the day's meals", () => {
  it("drops the snacks", () => {
    const day = [
      { is_snack: false },
      { is_snack: true },
      { is_snack: false },
      { is_snack: true },
    ];
    assert.equal(squareMeals(day).length, 2);
  });

  it("counts a row that has never heard of snacks", () => {
    // Every meal logged before migration 33. `is_snack` is a computed field on
    // the server so this cannot happen through the API — but the chip reads
    // whatever the panel hands it, and a rule that quietly dropped older rows
    // would rewrite the history of a required task.
    assert.equal(squareMeals([{}, {}]).length, 2);
  });
});

describe("a one-tap that is already on the list", () => {
  // The rows of 2026-11-09: one breakfast, tapped fifteen times.
  const tap = {
    date: "2026-11-09", hour: 8, preset: "eggs_yogurt_fruit_bowl",
    size: "large", quality: 4, flags: [],
  };

  it("writes one meal for fifteen taps on the same name", () => {
    // The loop `tapped` runs, one tap at a time: a tap writes only if the
    // list it is looking at does not have it yet.
    const rows = [];
    for (let i = 0; i < 15; i += 1) {
      if (!alreadyLogged(rows, tap)) rows.push({ ...tap, queued: true });
    }
    assert.equal(rows.length, 1);
  });

  it("knows a meal the laptop already has, not only a queued one", () => {
    // Sent, then tapped again: the panel's row carries its id and an ISO date.
    const sent = [{ id: 118, date: "2026-11-09", hour: 8, preset: "eggs_yogurt_fruit_bowl" }];
    assert.equal(alreadyLogged(sent, tap), true);
  });

  it("still writes the same name in another hour, on another day, or another name", () => {
    const rows = [{ ...tap, queued: true }];
    assert.equal(alreadyLogged(rows, { ...tap, hour: 12 }), false);
    assert.equal(alreadyLogged(rows, { ...tap, date: "2026-11-10" }), false);
    assert.equal(alreadyLogged(rows, { ...tap, preset: "chicken_salad" }), false);
  });

  it("writes on an empty day, or with no list at all", () => {
    assert.equal(alreadyLogged([], tap), false);
    assert.equal(alreadyLogged(undefined, tap), false);
  });

  it("does not take an unnamed meal for a named one", () => {
    // A meal logged through the form with no name has `preset: null`.
    assert.equal(alreadyLogged([{ ...tap, preset: null }], tap), false);
  });
});

describe("an answer that has gone stale", () => {
  // The bug this function was written for, found in the browser: name a beer,
  // then add `sugar` to the tags. The name row keeps being asked and stops
  // offering beer — so the old rule, which only dropped answers to questions
  // that had *disappeared*, left `beer` in the draft with nothing lit on
  // screen. The screen said one thing and the button would have posted
  // another, silently, which is the shape of the bug that cost a day of meals.

  it("drops a drink name the new tags no longer offer", () => {
    assert.deepEqual(
      prunedDraft(DRINKS, { tags: ["alcohol", "carbonated", "sugar"], name: "beer" }),
      { tags: ["alcohol", "carbonated", "sugar"] },
    );
  });

  it("keeps a drink name the tags still offer", () => {
    assert.deepEqual(
      prunedDraft(DRINKS, { tags: ["alcohol", "carbonated"], name: "beer" }),
      { tags: ["alcohol", "carbonated"], name: "beer" },
    );
  });

  it("drops a name once every tag is taken off", () => {
    // The older rule, still doing its job: with no tags the step is not asked
    // at all, so the answer goes with the question.
    assert.deepEqual(prunedDraft(DRINKS, { tags: [], name: "beer" }), { tags: [] });
  });

  it("still drops a solidity when the visit turns out to be urine", () => {
    // The branch rule this replaced, kept passing. Getting it wrong the other
    // way commits a row the table refuses after four taps have been spent.
    assert.deepEqual(
      prunedDraft(BATHROOM, { kind: "urine", solidity: "soft", color: "light" }),
      { kind: "urine", color: "light" },
    );
  });

  it("leaves a meal alone", () => {
    // Every meal row's options are a fixed table, so nothing here can go
    // stale. Worth pinning: this is the log where a wrong prune would throw
    // away a preset's fills and leave a half-answered form.
    const draft = { preset: "apple", size: "small", quality: 5, flags: ["snack"] };
    assert.deepEqual(prunedDraft(MEALS, draft), draft);
  });
});

describe("the session tree", () => {
  it("opens with the six umbrellas and nothing else", () => {
    const rows = focusLevels([]);
    assert.equal(rows.length, 1);
    assert.deepEqual(rows[0].options.map((n) => n.value), [
      "boxing", "sparring", "cardio", "strength", "sport", "other",
    ]);
  });

  it("grows a row per level answered and stops at a leaf", () => {
    assert.equal(focusLevels(["cardio"]).length, 2);
    assert.equal(focusLevels(["cardio", "steady"]).length, 3);
    assert.equal(focusLevels(["cardio", "steady", "run"]).length, 3);
  });

  it("numbers its own rows, so a filtered list still truncates correctly", () => {
    // `depth` is on the row and not the caller's array index, because the
    // client drops the rows that offer one option. With the index, truncating
    // the path on a re-answer silently became a no-op: tapping the first row
    // again appended instead of replacing, and the session logged the kind
    // that had been picked first.
    assert.deepEqual(focusLevels(["cardio", "steady"]).map((r) => r.depth), [0, 1, 2]);
    const forced = focusLevels([], prunedTree(["roadwork"]));
    assert.deepEqual(forced.map((r) => r.depth), [0]);
  });

  it("replaces the levels under a row that is answered again", () => {
    // What `depth` is for. The path is truncated to the row's own level before
    // the tap is appended, so a stale leaf cannot survive under a new branch.
    const repick = (path, depth, value) => [...path.slice(0, depth), value];
    const path = ["cardio", "steady", "run"];
    assert.deepEqual(repick(path, 0, "sparring"), ["sparring"]);
    assert.equal(sessionKind(repick(path, 0, "sparring")), "sparring");
    assert.equal(sessionFocus(repick(path, 0, "sparring")), null);
  });

  it("knows the kind from the first tap on every branch but cardio", () => {
    assert.equal(sessionKind(["boxing"]), "boxing");
    assert.equal(sessionKind(["sparring"]), "sparring");
    assert.equal(sessionKind(["strength"]), "strength");
    assert.equal(sessionKind(["other"]), "other");
    // The one that must be answered twice, and the reason the commit button
    // reads `sessionKind` rather than the length of the path.
    assert.equal(sessionKind(["cardio"]), null);
    assert.equal(sessionKind(["cardio", "hiit"]), "conditioning");
    assert.equal(sessionKind(["cardio", "steady"]), "roadwork");
  });

  it("stores a focus only for a path that reached a leaf", () => {
    // "no bottom level chosen == other". A half-path is a kind with no focus,
    // and storing it would invent a category meaning "they stopped here".
    assert.equal(sessionFocus(["cardio"]), null);
    assert.equal(sessionFocus(["cardio", "steady"]), null);
    assert.equal(sessionFocus(["cardio", "steady", "run"]), "cardio.steady.run");
    assert.equal(sessionFocus(["boxing"]), null);
    assert.equal(sessionFocus(["boxing", "mitts"]), "boxing.mitts");
  });

  it("ignores a path that has gone stale under an edited tree", () => {
    // Every reader walks rather than indexes, so a half-filled form open while
    // the tree changes underneath resolves to the part that still exists
    // instead of throwing or inventing a leaf.
    assert.equal(sessionKind(["cardio", "stairs", "run"]), null);
    assert.equal(sessionFocus(["boxing", "kettlebells"]), null);
  });

  it("offers no `other` on any row", () => {
    // The rule that saves a button on every screen: stopping is what "other"
    // would have meant. `other` at the top level is a SessionKind — the neck
    // and core circuits — and is a different word doing a different job.
    const walk = (nodes, depth) => {
      for (const node of nodes) {
        assert.ok(depth === 0 || node.value !== "other", node.value);
        if (node.children) walk(node.children, depth + 1);
      }
    };
    walk(SESSION_TREE, 0);
  });

  it("prints a leaf by its own words, not the whole path", () => {
    assert.equal(focusLabel("cardio.steady.stairmaster"), "stairmaster");
    assert.equal(focusLabel("strength.vjp.lower_french_contrast"), "lower french contrast");
    // A row from a table that has since been edited still has to print.
    assert.equal(focusLabel("cardio.steady.rowing"), "cardio.steady.rowing");
    assert.equal(focusLabel(null), null);
  });
});

describe("what the plan leaves to choose", () => {
  it("keeps only the branches that can reach an offered kind", () => {
    // `library.A` — cardio, your choice — offers roadwork, boxing or
    // conditioning. Rendering that as the tree with the rest pruned is what
    // lets one row of buttons ask the question instead of two.
    const tree = prunedTree(["roadwork", "boxing", "conditioning"]);
    assert.deepEqual(tree.map((n) => n.value), ["boxing", "cardio"]);
    assert.deepEqual(
      tree.find((n) => n.value === "cardio").children.map((n) => n.value),
      ["hiit", "steady"],
    );
  });

  it("prunes inside a branch, not just across the top", () => {
    const tree = prunedTree(["roadwork"]);
    assert.deepEqual(tree.map((n) => n.value), ["cardio"]);
    assert.deepEqual(tree[0].children.map((n) => n.value), ["steady"]);
  });

  it("leaves the tree alone when the plan names no shortlist", () => {
    assert.equal(prunedTree([]), SESSION_TREE);
    assert.equal(prunedTree(undefined), SESSION_TREE);
  });

  it("keeps every leaf under a kept branch reachable", () => {
    const tree = prunedTree(["sparring"]);
    assert.deepEqual(tree.map((n) => n.value), ["sparring"]);
    assert.equal(sessionFocus(["sparring", "touch"], tree), "sparring.touch");
  });
});
