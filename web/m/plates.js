// The fast ways onto the eat tab: the jug, and (below) a plate's numbers and
// the modifiers that ride on it.
//
// No DOM here, like `lifts.js`: what a tap posts, what a plate adds up to, and
// which chips a plate offers. `app.js` draws them. It imports `when.js` and
// nothing else, so the shell rule holds.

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
  const water = { tags: [], name: null, amount: jug.amount };
  return hour === now.getHours()
    ? { date: localISO(now), hour, minute: now.getMinutes(), ...water }
    : { date: dateForHour(hour, now), hour, ...water };
}

/** `36 oz` — never `36.0 oz`. */
export const jugWords = (jug) => `${Math.round(jug.oz * 10) / 10} oz`;
