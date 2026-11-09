// The date and the hour, which on this client are the whole point.
//
// [Invariant 1] says the browser owns "today" and the server never asks its
// own clock. On the desktop that is a correctness rule about a machine in WSL
// disagreeing with the tab in front of it. Here it is the feature: the phone
// decides what day and what hour an entry happened, writes both into the body,
// and the entry lands there whenever it eventually reaches the server — an
// hour later, or tomorrow morning when the laptop wakes up.
//
// So these two functions are the smallest and the most load-bearing file in
// this directory, and they are a copy of `app/api.js`'s rather than an import
// of it: that module is the desktop's HTTP client, and pulling it in for two
// lines of date formatting would pull `fetch` wrappers and an error class the
// phone has its own opinions about.

export const localISO = (d) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;

export const today = () => localISO(new Date());

/** The current hour, rounded down — what the three quick logs record.
 *
 *  Rounded because that is what can be answered truthfully from memory a
 *  minute later, and because a minutes field is another thing to tap on a
 *  budget of about four. */
export const nowHour = () => new Date().getHours();

/**
 * The date an entry picked at that hour actually belongs to.
 *
 * These five logs record what has already happened, so an hour later than the
 * clock cannot mean today — it means the most recent time it *was* that hour,
 * which is yesterday. The case is the one the picker exists for, arrived at
 * from the other side: noticing at half past midnight that dinner never got
 * logged, scrolling back to 8pm, and having the entry filed at 8pm *tonight* —
 * nineteen hours in the future, and missing from the day it happened on.
 *
 * Only the three quick logs use this. The check-in and the two measurements
 * carry no hour and are always today's.
 */
export const dateForHour = (hour, now = new Date()) => {
  const day = new Date(now);
  if (hour > now.getHours()) day.setDate(day.getDate() - 1);
  return localISO(day);
};

/** `14` -> `2pm`, `0` -> `12am`. */
export const clock = (hour) => {
  const h = ((hour % 24) + 24) % 24;
  const suffix = h < 12 ? "am" : "pm";
  return `${h % 12 === 0 ? 12 : h % 12}${suffix}`;
};

const DAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];
const MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ");

export const dayLabel = (d = new Date()) =>
  `${DAYS[d.getDay()]} ${MONTHS[d.getMonth()]} ${d.getDate()}`;

/** `8:12pm` — a wall-clock time, for the one line on screen that prints one.
 *
 *  `clock` is the hour alone because that is the resolution the logs record at.
 *  This is minutes as well, because the thing it stamps is not a log entry: it
 *  is when the laptop last answered, and "8pm" for something that happened at
 *  8:59 is the wrong side of an hour on the only line that says how stale the
 *  screen is. */
export const timeLabel = (d = new Date()) => {
  const h = d.getHours();
  return `${h % 12 === 0 ? 12 : h % 12}:${String(d.getMinutes()).padStart(2, "0")}${h < 12 ? "am" : "pm"}`;
};

/** `20:07` from a Date — the `HH:MM` every time field on the server takes, and
 *  the form an `<input type=time>` both reads and writes. */
export const hhmm = (d = new Date()) =>
  `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;

/** `20:07` -> `8:07pm`. What a stored time looks like on screen. */
export const clockTime = (value) => {
  const [h, m] = value.split(":").map(Number);
  return `${h % 12 === 0 ? 12 : h % 12}:${String(m).padStart(2, "0")}${h < 12 ? "am" : "pm"}`;
};

/** A quick-log row's time: `8pm` for a remembered hour, `8:07pm` for one
 *  logged as it happened. The minute is only ever present when it is true —
 *  see migration 37 — so its absence is printed as the hour it always was. */
export const entryClock = (hour, minute) =>
  minute == null ? clock(hour) : clockTime(`${String(hour).padStart(2, "0")}:${String(minute).padStart(2, "0")}`);

/**
 * The date a session that started at `HH:MM` belongs to.
 *
 * `dateForHour` at minute resolution, for the same reason: a session is logged
 * after it ends, and one that began at 11:15pm and is logged at 12:40am began
 * yesterday. A start later than the clock cannot be today's.
 */
export const dateForTime = (value, now = new Date()) => {
  const day = new Date(now);
  if (value > hhmm(now)) day.setDate(day.getDate() - 1);
  return localISO(day);
};

/** Hours from one `HH:MM` to the next occurrence of another — a night, which
 *  usually crosses midnight. The twin of `span_hours` in `models/common.py`. */
export const spanHours = (start, end) => {
  const mins = (v) => { const [h, m] = v.split(":").map(Number); return h * 60 + m; };
  return (((mins(end) - mins(start)) % 1440) + 1440) % 1440 / 60;
};

const pad2 = (n) => String(n).padStart(2, "0");

/**
 * The minute a clock's hand points at, from where a thumb is on the face.
 *
 * `dx`, `dy` are from the centre in screen axes (y grows downward), so 12 is
 * straight up and the angle runs clockwise. Snapped to `step` minutes — five on
 * the check-in, his pick: nobody knows they got into bed at 11:13.
 */
export const minuteAt = (dx, dy, step = 5) => {
  const turn = ((Math.atan2(dx, -dy) / (2 * Math.PI)) + 1) % 1;
  return (Math.round((turn * 60) / step) * step) % 60;
};

/** `HH:MM` with the minute set and the hour left alone — a tap on the face.
 *  A tap is a jump, not a turn, so it has no direction to carry the hour in:
 *  11:00pm tapped at :40 is 11:40pm, not the 10:40pm the shorter way round
 *  would give. */
export const setMinute = (value, minute) => `${value.slice(0, 2)}:${pad2(minute)}`;

/**
 * `HH:MM` with its minute hand *dragged* to `minute`, the hour carried along
 * the way a real clock's is: the hand takes the shorter way round, and crossing
 * 12 moves the hour. 11:55pm turned to :05 is 12:05am; 12:05am turned back to
 * :55 is 11:55pm again. Only for the small steps of a drag — see `setMinute`.
 *
 * This is the only way the night's hour changes — his choice, since bed is
 * within the same hour most nights and the hour hand is one more thing to grab
 * by mistake. A late night is a spin or two of the minute hand.
 */
export const turnTo = (value, minute) => {
  const [h, m] = value.split(":").map(Number);
  let delta = minute - m;
  if (delta > 30) delta -= 60;
  else if (delta < -30) delta += 60;
  const total = (((h * 60 + m + delta) % 1440) + 1440) % 1440;
  return `${pad2(Math.floor(total / 60))}:${pad2(total % 60)}`;
};

/** `7.5` -> `7h 30m`. */
export const hoursLabel = (hours) => {
  const total = Math.round(hours * 60);
  return `${Math.floor(total / 60)}h ${String(total % 60).padStart(2, "0")}m`;
};
