// Test day's arithmetic: what a number is against the last one and the first.
//
// No DOM and no imports, so it is legal in the shell (see `shell.test.js`) and
// testable on its own. The screen is `testscreen.js`.
//
// Everything here works from `TestPanel.days` (every past test day, oldest
// first, off `GET /api/testday` and cached on the phone) plus whatever is still
// in the queue. That is what lets "+2 on last week" show the moment the number
// is typed, in a gym with no signal: the comparison never waits on the laptop.
// The server reaches the same numbers for the Capacity hex in
// `dashboard/testday.py`; this side only ever shows changes, never scores.

/** The body re-rate's test id and unit — `testday.RERATE` on the server. */
export const RERATE = "body";
export const RERATE_UNIT = "0-10";
export const SIDES = ["left", "right"];

/** The parts a test is entered in: two sides, or the one unnamed part. */
export const partsOf = (spec) => (spec.sides ? SIDES : [""]);

/**
 * Every queued write folded onto the days the laptop last sent.
 *
 * `entries` are queue entries for `/api/testday`, oldest first. A value of
 * `null` is a result taken back. Conditions are only overwritten by the fields
 * an entry names — the server's rule, for the server's reason.
 */
export function withQueued(days, entries) {
  const byDate = new Map((days ?? []).map((day) => [day.date, {
    ...day, results: day.results.map((r) => ({ ...r })),
  }]));
  for (const { body } of entries ?? []) {
    if (!body?.date) continue;
    const day = byDate.get(body.date)
      ?? { date: body.date, sleep_h: null, fed_h: null, note: "", results: [] };
    for (const key of ["sleep_h", "fed_h", "note"]) {
      if (key in body) {
        day[key] = body[key];
        day.queued = true; // the conditions, as the screen says it: not sent yet
      }
    }
    for (const write of body.results ?? []) {
      const part = write.part ?? "";
      const at = day.results.findIndex((r) => r.test === write.test && r.part === part);
      if (write.value == null) {
        if (at >= 0) day.results.splice(at, 1);
        continue;
      }
      const row = { test: write.test, part, value: write.value, unit: write.unit ?? null, queued: true };
      if (at >= 0) day.results[at] = { ...day.results[at], ...row, unit: row.unit ?? day.results[at].unit };
      else day.results.push(row);
    }
    byDate.set(body.date, day);
  }
  return [...byDate.values()].sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0));
}

/** One day's result for a test and part, or null. */
export function resultOn(days, date, test, part = "") {
  const day = (days ?? []).find((d) => d.date === date);
  return day?.results.find((r) => r.test === test && r.part === part) ?? null;
}

/**
 * The two numbers a result is read against: the latest before `date`, and the
 * first ever — each `{date, value}` or null. Only rows in `unit` count (a row
 * whose unit is null was queued by this build and is in the protocol's unit),
 * so a test whose unit changed starts again rather than comparing across it.
 */
export function history(days, test, part, unit, date) {
  const rows = [];
  for (const day of days ?? []) {
    if (day.date >= date) continue;
    for (const r of day.results) {
      if (r.test === test && r.part === part && (r.unit == null || r.unit === unit)) {
        rows.push({ date: day.date, value: r.value });
      }
    }
  }
  return { last: rows.at(-1) ?? null, first: rows[0] ?? null };
}

/**
 * A value against an earlier one: `{diff, pct, good}`. `good` is null when
 * nothing changed, so a held number is neither praised nor flagged. `pct` is
 * null against a zero.
 */
export function delta(value, against, better) {
  if (against == null || value == null) return null;
  const diff = value - against;
  const pct = against === 0 ? null : (diff / Math.abs(against)) * 100;
  const good = diff === 0 ? null : (diff > 0) === (better === "higher");
  return { diff, pct, good };
}

const trim = (n) => String(Math.round(n * 10) / 10);

/** `+2 · +8%`, `−1.5`. A real minus sign, as everywhere else on the phone. */
export function deltaWords(d) {
  if (!d) return "";
  if (d.diff === 0) return "same";
  const sign = d.diff > 0 ? "+" : "−";
  const pct = d.pct == null ? "" : ` · ${sign}${trim(Math.abs(d.pct))}%`;
  return `${sign}${trim(Math.abs(d.diff))}${pct}`;
}

/** Left against right, percent of the stronger side; null when both are 0. */
export function asymmetry(left, right) {
  if (left == null || right == null) return null;
  const top = Math.max(left, right);
  return top <= 0 ? null : (Math.abs(left - right) / top) * 100;
}

/**
 * Hours since the last meal logged before `now` today, to the quarter hour, or
 * null. `meals` are the health panel's `meals_today` plus queued ones —
 * anything with `hour` and `minute`.
 */
export function hoursSinceEating(meals, now) {
  const minutes = now.getHours() * 60 + now.getMinutes();
  const eaten = (meals ?? [])
    .map((m) => (m.hour ?? 0) * 60 + (m.minute ?? 0))
    .filter((at) => at <= minutes);
  if (!eaten.length) return null;
  return Math.round(((minutes - Math.max(...eaten)) / 60) * 4) / 4;
}

/**
 * Read a typed number. `''` is "nothing typed" (undefined), a non-number or a
 * negative is null (refused); otherwise the number.
 */
export function parseValue(text, max = Infinity) {
  const raw = String(text ?? "").trim().replace(",", ".");
  if (raw === "") return undefined;
  const value = Number(raw);
  if (!Number.isFinite(value) || value < 0 || value > max) return null;
  return value;
}

const WEEKDAY_NAMES = ["sunday", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday"];

/**
 * Whether `date` is the day the tab belongs on the bar: testday.toml's
 * `[day].weekday`, as the last `TestPanel` carried it. A phone that has not
 * heard one yet (or a panel from before 2026-11-30) keeps the old rule,
 * Saturday and Sunday, rather than hiding the tab every day.
 */
export const testDayOn = (date, weekday) => {
  const day = new Date(`${date}T12:00:00`).getDay();
  const at = WEEKDAY_NAMES.indexOf(weekday ?? "");
  return at < 0 ? day === 0 || day === 6 : day === at;
};
