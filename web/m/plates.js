// The fast ways onto the eat tab: the jug, and (below) a plate's numbers and
// the modifiers that ride on it.
//
// No DOM here, like `lifts.js`: what a tap posts, what a plate adds up to, and
// which chips a plate offers. `app.js` draws them. It imports `when.js` and
// `logs.js`, which imports nothing, so the shell rule holds.

import { mealItem, mealMatches, mealName, newMealSlug } from "../app/logs.js";
import { dateForHour, localISO } from "./when.js";

// --- the jug -------------------------------------------------------------------
//
// He drinks from one jug all day and never logged it: a jug is not one of the
// six container buttons, and typing its size every refill is exactly the tax
// the amount row exists not to charge. `[drinks].jug_oz` on the laptop is the
// size; the panel hands it over as `{oz, amount}`, amount already in drinks.

/** How long the cap stays "logged · undo" after a tap. Long enough to catch a
 *  stray thumb, short enough that the next refill an hour later is a fresh
 *  cap and not an undo. */
export const JUG_FRESH_MS = 3 * 60_000;

/**
 * What a "finished my jug" tap posts.
 *
 * Plain water — no tags, no name, because by composition that is all a jug is —
 * at the hour bar's time, which is the editable time every quick log uses.
 * When the bar is on the hour it is now, the jug was finished just now, so the
 * minute goes on too, read from the clock at the tap: the `exact time` rule.
 * On any other hour it is that hour, remembered, and the date follows the hour
 * (`dateForHour`: an hour later than now is yesterday's).
 */
export function jugBody(jug, hour, now = new Date()) {
  return { ...timeBody(hour, now), tags: [], name: null, amount: jug.amount };
}

/** The when of a one-tap entry — the jug, a photo meal — from the hour bar:
 *  to the minute when the bar is on the hour it is now (it happened just now),
 *  otherwise that hour, dated by `dateForHour`. */
export function timeBody(hour, now = new Date()) {
  return hour === now.getHours()
    ? { date: localISO(now), hour, minute: now.getMinutes() }
    : { date: dateForHour(hour, now), hour };
}

/** `36 oz` — never `36.0 oz`. */
export const jugWords = (jug) => `${Math.round(jug.oz * 10) / 10} oz`;

// --- a plate's modifiers -------------------------------------------------------
//
// "A usual plate in one tap with modifier taps; not a whole menu." The plate is
// logged by the tap; the receipt card under it then carries the plate's few
// commonest modifiers as chips — `+ sweet potato`, `no ranch` — learned on the
// laptop (`menu.offered_mods`) and faded after thirty kept days unused. Each
// chip toggles a `{kind, target}` on the queued meal's body, so a modifier is a
// tap and never a form.

/** How many chips the card shows before "more". */
export const MOD_CHIPS = 4;

const sameMod = (a, b) => a.kind === b.kind && a.target === b.target;

/** Whether `mod` is among `mods`. */
export const hasMod = (mods, mod) => (mods ?? []).some((one) => sameMod(one, mod));

/** `mods` with `mod` switched: on if it was off, off if it was on. */
export const toggleMod = (mods, mod) =>
  hasMod(mods, mod) ? (mods ?? []).filter((one) => !sameMod(one, mod)) : [...(mods ?? []), mod];

/** The words on a chip for a modifier that came off a body rather than the
 *  laptop's list: `no ranch`, `+ sweet potato`. An add-on typed on this phone
 *  and not sent yet has its words on the body as `label`. */
export function modText(menu, mod) {
  if (mod.kind === "drop") return `no ${mod.target}`;
  return `+ ${mod.label ?? mealName(menu, mod.target) ?? mod.target}`;
}

/**
 * The chips on the card, as `{ mod, text }`: the plate's top few, then any
 * modifier that is on and was not among them — a chip you switched on from
 * "more" must not vanish the moment you switch it on.
 */
export function modChips(menu, slug, mods, n = MOD_CHIPS) {
  const top = (mealItem(menu, slug)?.mods ?? [])
    .slice(0, n)
    .map((one) => ({ mod: { kind: one.kind, target: one.target }, text: one.label }));
  const extra = (mods ?? [])
    .filter((one) => !top.some((chip) => sameMod(chip.mod, one)))
    .map((one) => ({ mod: one, text: modText(menu, one) }));
  return [...top, ...extra];
}

/** Behind "more": the rest of the laptop's list, then a `no …` for every item
 *  on the plate — each only once, and none already a chip. */
export function moreMods(menu, slug, shown) {
  const item = mealItem(menu, slug);
  const rest = (item?.mods ?? [])
    .map((one) => ({ mod: { kind: one.kind, target: one.target }, text: one.label }));
  const drops = (item?.items ?? [])
    .map((one) => ({ mod: { kind: "drop", target: one.name }, text: `no ${one.name}` }));
  const seen = (shown ?? []).map((chip) => chip.mod);
  const out = [];
  for (const chip of [...rest, ...drops]) {
    if (hasMod(seen, chip.mod)) continue;
    seen.push(chip.mod);
    out.push(chip);
  }
  return out;
}

/** Add-ons matching typed words: any plate on the menu but this one. */
export const addOnMatches = (menu, text, slug, n = 4) =>
  mealMatches(menu, text, n + 1)
    .filter((item) => item.slug !== slug)
    .slice(0, n)
    .map((item) => ({ mod: { kind: "add", target: item.slug }, text: `+ ${mealName(menu, item.slug)}` }));

/** An add-on nobody has named yet, from typed words, or null. Always a base
 *  plate (`a doughnut`, not `chicken salad · a doughnut`): a thing you put on
 *  top of one plate is a thing you can put on top of another. The words ride
 *  on the body as `label`, the way a new meal name's do. */
export function newAddOn(text) {
  const target = newMealSlug(text);
  const words = String(text ?? "").trim().slice(0, 40);
  return target && words ? { kind: "add", target, label: words } : null;
}

// --- a plate's numbers ------------------------------------------------------------
//
// The laptop works these out (`dashboard/plates.py`) and the menu carries each
// plate's items, already borrowed from the parent for a variation with none of
// its own. This is the same sum for a meal the laptop has not seen yet — the
// one on the receipt card — so the card can say what it adds up to now.

const NUMBERS = ["kcal", "protein", "carbs", "fat"];
const TRUST = ["estimate", "label", "typed"];

/** What these items add up to, as the laptop's `Macros`, or null for none. */
export function total(items, partial = false) {
  if (!items?.length) return null;
  const out = {};
  for (const key of NUMBERS) {
    const known = items.map((item) => item[key]).filter((value) => value != null);
    out[key] = known.length ? Math.round(known.reduce((a, b) => a + b, 0) * 10) / 10 : null;
    partial = partial || known.length < items.length;
  }
  const source = items
    .map((item) => item.source ?? "estimate")
    .sort((a, b) => TRUST.indexOf(a) - TRUST.indexOf(b))[0];
  const sure = items.map((item) => item.confidence).filter((value) => value != null);
  return { ...out, partial, source, confidence: sure.length ? Math.min(...sure) : null };
}

/** One meal body's numbers: its plate, less what it drops, plus what it adds. */
export function mealMacros(menu, body) {
  const mods = body?.mods ?? [];
  const dropped = new Set(mods.filter((mod) => mod.kind === "drop").map((mod) => mod.target));
  const parts = [];
  let partial = false;
  if (body?.preset) {
    const base = mealItem(menu, body.preset)?.items ?? [];
    partial = !base.length;
    parts.push(...base.filter((item) => !dropped.has(item.name)));
  }
  for (const mod of mods) {
    if (mod.kind !== "add") continue;
    const extra = mealItem(menu, mod.target)?.items ?? [];
    partial = partial || !extra.length;
    parts.push(...extra);
  }
  return total(parts, partial);
}

const SOURCE_WORD = { estimate: "est", label: "label", typed: "yours" };
const whole = (value) => (value == null ? "?" : String(Math.round(value)));

/** `≈ 980 kcal · 85p 40c 52f · est` — `≥` when it is a floor — or null. */
export function macroLine(macros) {
  if (!macros) return null;
  const { kcal, protein, carbs, fat, partial, source } = macros;
  return `${partial ? "≥" : "≈"} ${whole(kcal)} kcal · ${whole(protein)}p ${whole(carbs)}c ${whole(fat)}f`
    + ` · ${SOURCE_WORD[source] ?? source}`;
}

/** `85 g · 20 kcal · 2p 3c 0f` — one item's row on the plate sheet. */
export function itemLine(item) {
  const grams = item.grams == null ? "" : `${whole(item.grams)} g · `;
  return `${grams}${whole(item.kcal)} kcal · ${whole(item.protein)}p ${whole(item.carbs)}c ${whole(item.fat)}f`;
}

/**
 * The menu with item edits still in the queue applied, so a number corrected
 * on this phone is the number on this phone before the laptop has heard. The
 * laptop's rule for a borrowing variation is followed: the first edit gives it
 * its own copy of its parent's items (`Repository._own_items`).
 *
 * `entries` are queue entries, oldest first; only the two plate paths count.
 */
export function withItemEdits(menu, entries) {
  const edits = (entries ?? []).filter((entry) =>
    entry.path === "/api/plate/item" || entry.path === "/api/plate/item/delete");
  if (!edits.length) return menu;
  const out = (menu ?? []).map((item) => ({ ...item }));
  for (const { path, body } of edits) {
    let plate = out.find((item) => item.slug === body.plate);
    if (!plate) {
      plate = { slug: body.plate, label: body.plate.split(".").pop().replace(/_/g, " "), items: [], live: false };
      out.push(plate);
    }
    let items = [...(plate.items ?? [])];
    if (path.endsWith("/delete")) {
      items = items.filter((item) => item.name !== body.name);
    } else {
      const { name, was, grams = null, kcal = null, protein = null, carbs = null, fat = null } = body;
      const typed = { name, grams, kcal, protein, carbs, fat, source: "typed", confidence: null };
      const at = items.findIndex((item) => item.name === (was ?? name));
      if (at >= 0) items[at] = typed;
      else items.push(typed);
    }
    plate.items = items;
    plate.borrowed = false;
    plate.macros = total(items);
  }
  return out;
}

/** A number box's text as a number, null for empty, or undefined for junk —
 *  the sheet refuses to save that rather than posting a zero. */
export function numberIn(text, max) {
  const raw = String(text ?? "").trim();
  if (!raw) return null;
  const value = Number(raw);
  return Number.isFinite(value) && value >= 0 && value <= max ? value : undefined;
}
