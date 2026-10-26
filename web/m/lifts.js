// What you lifted, while you are lifting it.
//
// The session tab shows a block's table (`workouts.toml`, compiled by the
// laptop onto `panel.plan.workouts`) and gives the rows that are lifts a box.
// This file is everything about those boxes that is not DOM: the draft they
// are typed into, turning the draft into the `lifts` a session posts, the "as
// written" fill, and the "last time" line. It imports nothing, so the shell
// rule holds trivially.
//
// --- why this one is a draft and the rest of the session is not ---------------
//
// `session` in app.js is deliberately not persisted: it is answered in one
// sitting on the way out of a gym. These boxes are the opposite case. They are
// filled across an hour, a set at a time, with the phone locked in between --
// and iOS discards a backgrounded web app whenever it likes. A draft that only
// lived in memory would be a workout typed in and gone by the last set. So it
// is in `localStorage`, keyed by the block's plan key, and cleared when the
// session that carries it is logged.
//
// Kept for today's keys only. A plan key starts with its date, so yesterday's
// half-typed Thursday is recognisable and binned rather than shown under
// today's heading, which is `held.js`'s rule for the same reason.

const KEY = "dashboard.m.lifts";

const FIELDS = {
  load: ["weight", "sets", "reps"],
  hold: ["seconds", "sets"],
  reps: ["sets", "reps"],
};

/** The boxes a row of this measure has, in the order they are drawn. */
export const fieldsOf = (measure) => FIELDS[measure] ?? [];

const LIMITS = {
  weight: { min: 0, max: 1500, whole: false },
  sets: { min: 1, max: 20, whole: true },
  reps: { min: 1, max: 100, whole: true },
  seconds: { min: 1, max: 600, whole: true },
};

function readAll() {
  try {
    const held = JSON.parse(localStorage.getItem(KEY) ?? "{}");
    return held && typeof held === "object" && !Array.isArray(held) ? held : {};
  } catch {
    return {};
  }
}

/** The draft for one block: `{ [lift]: { weight, sets, reps, seconds } }`,
 *  every value the string as typed. Empty for a key from another day. */
export function liftDraft(planKey, today) {
  if (!String(planKey).startsWith(`${today}:`)) return {};
  const held = readAll()[planKey];
  return held && typeof held === "object" ? held : {};
}

/** Replace one block's draft. Anything not keyed to `today` is dropped on the
 *  way past. A storage that refuses is shrugged off -- the boxes still hold
 *  what was typed for as long as the app stays open. */
export function setLiftDraft(planKey, today, values) {
  const kept = Object.fromEntries(
    Object.entries(readAll()).filter(([key]) => key.startsWith(`${today}:`)),
  );
  if (values && Object.keys(values).length) kept[planKey] = values;
  else delete kept[planKey];
  try {
    localStorage.setItem(KEY, JSON.stringify(kept));
  } catch { /* see above */ }
}

export const clearLiftDraft = (planKey, today) => setLiftDraft(planKey, today, null);

/** "As written": the target's exact numbers, as box values. Only what the
 *  target knows -- a pull-up "at RPE 7" fills sets and reps and leaves the
 *  weight for you. */
export function asWritten(row) {
  const out = {};
  for (const field of fieldsOf(row.measure)) {
    const value = row.target?.[field];
    if (value != null) out[field] = String(value);
  }
  return out;
}

/** Whether "as written" would fill anything at all. */
export const canFill = (row) => Object.keys(asWritten(row)).length > 0;

function number(text, field) {
  const raw = String(text ?? "").trim();
  if (!raw) return { blank: true };
  const value = Number(raw);
  const { min, max, whole } = LIMITS[field];
  if (!Number.isFinite(value) || value < min || value > max) return { bad: true };
  if (whole && !Number.isInteger(value)) return { bad: true };
  return { value };
}

/**
 * The draft, as the `lifts` a session posts -- plus the rows that cannot be.
 *
 * A row with every box empty is not an entry: you skipped it, or did not get
 * to it, and either is a real answer. A row with some boxes filled must be
 * finished, because "4 sets of something" is not a number anyone can read
 * back. The weight is the exception: a load row with no weight is bodyweight,
 * which is what a pull-up with nothing on the belt is.
 */
export function liftEntries(rows, values) {
  const lifts = [];
  const bad = [];
  for (const row of rows) {
    if (!row.lift) continue;
    const typed = values?.[row.lift] ?? {};
    const parsed = Object.fromEntries(fieldsOf(row.measure).map((f) => [f, number(typed[f], f)]));
    if (Object.values(parsed).every((p) => p.blank)) continue;
    const needed = fieldsOf(row.measure).filter((f) => f !== "weight");
    if (Object.values(parsed).some((p) => p.bad) || needed.some((f) => parsed[f].blank)) {
      bad.push(row.lift);
      continue;
    }
    const entry = { lift: row.lift };
    for (const [field, p] of Object.entries(parsed)) if (!p.blank) entry[field] = p.value;
    lifts.push(entry);
  }
  return { lifts, bad };
}

/** `145 × 4×3`, `20 s × 2`, `2×4` -- one logged row, short. */
export function doneLine(entry) {
  if (!entry) return "";
  if (entry.seconds != null) return `${entry.seconds} s × ${entry.sets}`;
  const dose = `${entry.sets}×${entry.reps}`;
  return entry.weight != null ? `${entry.weight} × ${dose}` : dose;
}

/** `last 10/26 · 145 × 4×3`, or "" when the lift has never been logged. */
export function lastLine(entry) {
  if (!entry) return "";
  const [, month, day] = String(entry.date).split("-").map(Number);
  return `last ${month}/${day} · ${doneLine(entry)}`;
}
