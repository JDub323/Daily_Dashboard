// The goals board's words: one goal's progress figure and its state, as text.
//
// Pure, so `node --test` can hold them still — the panel that draws them is
// in panels/goals.js. Nothing here decides a state: the server works out
// "unclear", "behind" and the rest, and this only says them.

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** `2027-01-10` -> `Jan 10`, without a Date, so no timezone can move it. */
export function shortDate(iso) {
  if (!iso) return "";
  const [, month, day] = iso.split("-").map(Number);
  return `${MONTHS[month - 1]} ${day}`;
}

/** Seconds as `m:ss` — a 5k time. */
export function clock(seconds) {
  const whole = Math.round(seconds);
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
}

/**
 * The goal's numbers as it shows them: m:ss for a time, otherwise one
 * decimal if any of the three has one — so 182.4 → 181.0, not 182.4 → 181 —
 * and whole numbers for a lift.
 */
export function numberFormatter(goal) {
  if (goal.time) return clock;
  const values = [goal.start, goal.target, goal.current].filter((v) => v != null);
  const digits = values.some((v) => !Number.isInteger(v)) ? 1 : 0;
  return (v) => v.toFixed(digits);
}

/**
 * The one line a row says about where the goal is.
 *
 * - number:   `182.4 → 181.0 lb by Jan 10`, or `3.1 → 15 mi this week`
 * - steps:    `2/5 steps · next: book it by Dec 23`
 * - decision: `decide by Dec 27 · 3 options`, or `chose: decline`
 */
export function figure(goal) {
  if (goal.kind === "number") {
    const fmt = numberFormatter(goal);
    const now = goal.current ?? goal.start;
    const from = now == null ? "—" : fmt(now);
    const to = goal.target == null ? "?" : fmt(goal.target);
    const unit = goal.unit ? ` ${goal.unit}` : "";
    const when = goal.source === "miles_week" ? " this week"
      : goal.by ? ` by ${shortDate(goal.by)}` : "";
    return `${from} → ${to}${unit}${when}`;
  }
  if (goal.kind === "steps") {
    if (!goal.steps.length) return goal.by ? `no steps · by ${shortDate(goal.by)}` : "no steps";
    const done = goal.steps.filter((s) => s.done).length;
    const count = `${done}/${goal.steps.length} step${goal.steps.length === 1 ? "" : "s"}`;
    if (!goal.next) return count;
    const by = goal.next.by ? ` by ${shortDate(goal.next.by)}` : "";
    return `${count} · next: ${goal.next.text}${by}`;
  }
  if (goal.choice) return `chose: ${goal.choice}`;
  const options = `${goal.options.length} option${goal.options.length === 1 ? "" : "s"}`;
  return goal.by ? `decide by ${shortDate(goal.by)} · ${options}` : options;
}

/** `on track`, `behind`, `overdue`, `done`, or `unclear: needs a target, a by-date`. */
export function stateLabel(goal) {
  if (goal.state === "unclear") return `unclear: needs ${goal.missing.join(", ")}`;
  if (goal.state === "on_track") return "on track";
  return goal.state;
}

/** The colour class a state is drawn in. Unclear is the alarm. */
export function stateClass(goal) {
  return {
    done: "gold",
    unclear: "bad",
    overdue: "bad",
    behind: "goal-behind",
    on_track: "ok",
  }[goal.state] ?? "faint";
}

/** Where a computed number comes from, for the open row. */
export function sourceNote(goal) {
  return {
    weight7d: "from the scale: the 7-day trend",
    best5k: "fastest run of 4.9 km or more this season, scaled to 5 km",
    miles_week: "miles run since Sunday",
    manual: "typed here",
  }[goal.source] ?? "";
}

/** `3 unclear · 1 behind · 2 done` — the board's header count. */
export function tally(goals) {
  const order = ["unclear", "overdue", "behind", "done"];
  const counts = new Map(order.map((s) => [s, 0]));
  for (const goal of goals) if (counts.has(goal.state)) counts.set(goal.state, counts.get(goal.state) + 1);
  return order.filter((s) => counts.get(s)).map((s) => `${counts.get(s)} ${s}`).join(" · ");
}
