// The week's quotas, as the strip over the week grid reads them.
//
// Two halves, from two places. What is *done* is the server's (`s.quotas`,
// from `dashboard/quotas.py`): sessions, watch activities, math attempts. What
// is *placed* is counted here, off the events the grid already fetched — the
// strip exists so Sunday night has a checklist: is there enough on the
// calendar to make the week?
//
// Pure and import-free, so `node --test` can hold it without a document.

/** Does this title name the quota? A word *starting* with a keyword, case
 *  folded: "Lift — legs" and "lifting" count for `lift`, "brunch" does not
 *  count for `run`. */
export function matches(title, keywords) {
  const words = String(title ?? "").toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
  return keywords.some((k) => {
    const key = k.toLowerCase();
    return words.some((w) => w.startsWith(key));
  });
}

/** An event's length in minutes; 0 for an all-day one, which says nothing
 *  about how long the work was. */
function lengthOf(event) {
  if (!event.start || !event.end) return 0;
  const at = (hhmm) => {
    const [h, m] = hhmm.split(":").map(Number);
    return h * 60 + m;
  };
  return Math.max(0, at(event.end) - at(event.start));
}

/**
 * One quota, read against the week's events.
 *
 * `onCal` is every matching event in the week, past ones included — it is what
 * he placed. `ahead` is only today onward, counted the quota's way (events, or
 * their minutes): a past event that was not done is not coming back, and one
 * that was done is already in `done`. `short` is the alarm: done plus what is
 * still placed ahead falls short of the target. Miles never alarm.
 */
export function readQuota(quota, events, today) {
  const hits = events.filter((e) => matches(e.title, quota.keywords));
  const coming = hits.filter((e) => e.date >= today);
  const ahead = quota.placed_counts === "minutes"
    ? coming.reduce((sum, e) => sum + lengthOf(e), 0)
    : coming.length;
  return {
    onCal: hits.length,
    ahead,
    short: quota.placed_counts !== "never" && quota.done + ahead < quota.target,
    full: quota.done >= quota.target,
  };
}

/** `12.5` -> "12.5", `3` -> "3": miles keep their tenth, counts do not. */
export const figure = (n, unit) => (unit === "mi" ? n.toFixed(1) : String(Math.round(n)));
