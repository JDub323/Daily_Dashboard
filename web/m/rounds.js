// Boxing, minus the DOM: the round clock's arithmetic, the rounds it has
// timed, and the week they count towards.
//
// He does not wear the watch boxing, so this clock is the only thing that can
// time his punching work. Everything here is pure or a `localStorage` slot,
// and it imports nothing, so the shell rule holds trivially and every rule in
// it can be run under `node --test` (`tests/js/mrounds.test.js`). The overlay
// that draws the clock is `ring.js`; the session tab's rows are `boxing.js`.
//
// --- the clock is a function of the wall clock ---------------------------------
//
// Not a counter ticked by an interval. iOS throttles timers on a page it is not
// showing and discards a backgrounded web app whenever it likes, so a clock
// that counts its own ticks loses the round you locked the phone during. This
// one stores *when* the running phase began and how long it had already run
// before its last pause; every reading is `now` against that. `advance` walks
// the phases up to `now` in one go, emitting what happened on the way, so a
// clock reopened after the app was killed mid-round arrives where it should,
// with every finished round logged at its true length.
//
// --- where a finished round goes ------------------------------------------------
//
// Into a draft (`dashboard.m.rounds`), keyed by date, the moment it finishes --
// "each finished round logs itself". Not straight into the queue: a round is a
// block inside a session (migration 45), and the session does not exist until
// it is logged with its RPE. So the draft rides on the next boxing or sparring
// session logged, as `rounds`, and the queue proves one delivery for both. A
// round in the draft is never lost to a rollover: yesterday's is kept, and the
// session tab offers it as yesterday's session.

export const MODES = [
  { value: "shadow", label: "shadow" },
  { value: "bag", label: "heavy bag", short: "bag" },
  { value: "mitts", label: "mitts" },
  { value: "speed_bag", label: "speed bag", short: "speed" },
  { value: "slip_bag", label: "slip / reflex", short: "slip" },
  { value: "rope", label: "jump rope", short: "rope" },
  { value: "spar", label: "spar" },
];

export const modeLabel = (mode) => MODES.find((m) => m.value === mode)?.label ?? String(mode ?? "");
export const modeShort = (mode) => {
  const one = MODES.find((m) => m.value === mode);
  return one?.short ?? one?.label ?? String(mode ?? "");
};

/** The kinds of session a clocked round rides on. Everything else leaves the
 *  draft where it is, for the next one. */
export const CARRIES = new Set(["boxing", "sparring"]);

/** A rough count of hard shots to the head. `HeadShots` in common.py. */
export const HEAD = ["0", "1-2", "3-5", "6-10", "11+"];

/** `FILM_PATTERN` in models/boxing.py. Checked here before a spar is queued,
 *  because a 422 is what the queue drops, and it would take the session. */
export const FILM_RE = /^https?:\/\/\S{3,}$/;
export const filmOk = (text) => {
  const t = String(text ?? "").trim();
  return !t || (FILM_RE.test(t) && t.length >= 10 && t.length <= 500);
};

/** Seconds a round must have run to be logged when the clock is stopped in
 *  the middle of one. A tap on stop three seconds in is not a round. */
export const MIN_PARTIAL_S = 30;

/** The count-in before round one: gloves on, mouthguard in. */
export const READY_S = 10;

/** When the warning goes, before the end of a round or a rest. */
export const WARN_S = 10;

/** `2:00`, `1:15`, `0:07`. */
export function mmss(seconds) {
  const s = Math.max(0, Math.ceil(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/** `6 × 2:00`. */
export const timing = (rounds, roundS) => `${rounds} × ${mmss(roundS)}`;

const localISO = (d) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const hm = (d) => `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;

// --- storage ------------------------------------------------------------------------

function read(key, fallback) {
  try {
    const held = JSON.parse(localStorage.getItem(key) ?? "null");
    return held ?? fallback;
  } catch {
    return fallback;
  }
}

function write(key, value) {
  try {
    if (value == null) localStorage.removeItem(key);
    else localStorage.setItem(key, JSON.stringify(value));
    return true;
  } catch {
    return false;
  }
}

// The laptop's last `boxing` block, kept until a newer one replaces it -- the
// meal menu's rule (`held.js`), for the meal menu's reason. The laptop sleeps
// through practice most evenings; a clock with no cards because the laptop has
// not answered since lunch is a clock that fails in the pit.
const BOXING_KEY = "dashboard.m.boxing";

const isBoxing = (b) => Boolean(b) && typeof b === "object" && Array.isArray(b.cards)
  && Array.isArray(b.presets);

export function rememberBoxing(boxing, at = new Date()) {
  if (!isBoxing(boxing)) return false;
  return write(BOXING_KEY, { at: at.toISOString(), boxing });
}

/** `{ at, boxing }`, or null. */
export function recallBoxing() {
  const held = read(BOXING_KEY, null);
  return held && isBoxing(held.boxing) ? held : null;
}

// The rounds the clock has timed that no session has carried yet.
const DRAFT_KEY = "dashboard.m.rounds";

function drafts() {
  const held = read(DRAFT_KEY, {});
  return held && typeof held === "object" && !Array.isArray(held) ? held : {};
}

const yesterdayOf = (dayISO) => {
  const [y, m, d] = dayISO.split("-").map(Number);
  return localISO(new Date(y, m - 1, d - 1));
};

/** Today's and yesterday's, and nothing older -- an older round would be
 *  offered as a session nobody remembers the RPE of. */
function keep(all, todayISO) {
  const days = new Set([todayISO, yesterdayOf(todayISO)]);
  return Object.fromEntries(Object.entries(all).filter(([day, list]) =>
    days.has(day) && Array.isArray(list) && list.length));
}

/** The rounds timed on `day`, oldest first. */
export const roundsOn = (day) => (Array.isArray(drafts()[day]) ? drafts()[day] : []);

/** Every day with rounds waiting, oldest first, within the two kept. */
export const draftDays = (todayISO) => Object.keys(keep(drafts(), todayISO)).sort();

/** Add a finished round. Idempotent on `key`, so a clock re-advanced after the
 *  app was killed between the two writes cannot log one round twice. */
export function addRound(round, todayISO) {
  const all = keep(drafts(), todayISO);
  const list = all[round.date] ?? [];
  if (list.some((r) => r.key === round.key)) return false;
  all[round.date] = [...list, round];
  return write(DRAFT_KEY, all);
}

/** Take `day`'s rounds off the draft -- once they are in the queue, which is
 *  the record from then on. */
export function clearRounds(day, todayISO) {
  const all = keep(drafts(), todayISO);
  delete all[day];
  return write(DRAFT_KEY, Object.keys(all).length ? all : null);
}

/** One round off the draft, by key: a round you know was a mistake. */
export function dropRound(day, key, todayISO) {
  const all = keep(drafts(), todayISO);
  all[day] = (all[day] ?? []).filter((r) => r.key !== key);
  if (!all[day].length) delete all[day];
  return write(DRAFT_KEY, Object.keys(all).length ? all : null);
}

/** A draft round as the `RoundEntry` a session posts. */
export const roundEntry = (r) => {
  const out = { mode: r.mode, seconds: r.seconds, source: r.source ?? "clock" };
  if (r.planned) out.planned = r.planned;
  if (r.started) out.started = r.started;
  if (r.card) out.card = r.card;
  return out;
};

/** Typed rounds -- `[{ mode, count, round_s }]` -- as entries. The seconds are
 *  the length you said, and `source` says that is what they are. */
export const typedEntries = (groups) => groups
  .filter((g) => g.mode && g.count > 0 && g.round_s > 0)
  .flatMap((g) => Array.from({ length: g.count }, () => ({
    mode: g.mode, seconds: g.round_s, planned: g.round_s, source: "typed",
  })));

/** `mitts 6 × 2:00 · bag 3 × 3:00` -- runs of the same mode and length. A
 *  round ended early prints its own length. */
export function summary(rounds) {
  const runs = [];
  for (const r of rounds) {
    const length = r.planned ?? r.seconds;
    const short = r.seconds < length;
    const last = runs[runs.length - 1];
    if (last && last.mode === r.mode && last.length === length && !short && !last.short) last.n += 1;
    else runs.push({ mode: r.mode, length: short ? r.seconds : length, n: 1, short });
  }
  return runs.map((run) => `${modeShort(run.mode)} ${run.n} × ${mmss(run.length)}`).join(" · ");
}

/** The stretch of the clock the rounds took: first bell to last bell, as the
 *  `started` and `minutes` a session wants. Measured, so the session form
 *  offers it on a button that says where it came from -- never pre-filled. */
export function clockSpan(rounds) {
  const timed = rounds.filter((r) => r.source !== "typed" && r.startedAt && r.seconds);
  if (!timed.length) return null;
  const first = Math.min(...timed.map((r) => r.startedAt));
  const last = Math.max(...timed.map((r) => r.endedAt ?? r.startedAt + r.seconds * 1000));
  return {
    started: hm(new Date(first)),
    minutes: Math.max(1, Math.min(600, Math.round((last - first) / 60000))),
  };
}

/** A spar card's rounds and length off the clock's spar rounds -- the most
 *  common length among them, and how many. */
export function sparFromClock(rounds) {
  const spar = rounds.filter((r) => r.mode === "spar" && r.source !== "typed");
  if (!spar.length) return null;
  const lengths = new Map();
  for (const r of spar) lengths.set(r.planned ?? r.seconds, (lengths.get(r.planned ?? r.seconds) ?? 0) + 1);
  const [roundS] = [...lengths.entries()].sort((a, b) => b[1] - a[1])[0];
  return { rounds: Math.min(20, spar.length), round_s: Math.max(30, Math.min(600, roundS)) };
}

// --- the clock --------------------------------------------------------------------
//
// A plan is what to run: `{ mode, card, name, rounds, round_s, rest_s, split,
// split_names, focus: [], holder: [], every, between }`. A state is where it
// is: `{ id, plan, phase, n, at, ran, told, paused }`, where `phase` is ready,
// round, rest or done, `n` the round (1-based), `at` the wall-clock ms the phase
// last started running, `ran` the ms it had run before that, and `told` how far
// into the phase its events have been reported.

/** A card or a preset, as a plan. A card's own timing wins unless `timing`
 *  says otherwise -- you can run the Range card at bout-1 length. */
export function planOf({ mode, card = null, timing: t = null }) {
  const rounds = t?.rounds ?? card?.rounds ?? 3;
  const roundS = t?.round_s ?? card?.round_s ?? 120;
  const restS = t?.rest_s ?? card?.rest_s ?? 60;
  const per = card?.round ?? [];
  return {
    mode: card?.mode ?? mode,
    card: card?.id ?? null,
    name: card?.name ?? null,
    rounds,
    round_s: roundS,
    rest_s: restS,
    split: card?.split ?? [],
    split_names: card?.split_names ?? [],
    // A card written for six rounds run as three keeps its first three; run as
    // eight, the last two have no focus of their own and show `every`.
    focus: Array.from({ length: rounds }, (_, i) => per[i]?.do ?? null),
    holder: Array.from({ length: rounds }, (_, i) => per[i]?.holder ?? null),
    every: card?.every ?? null,
    between: card?.between ?? null,
    note: card?.holder ?? null,
  };
}

export function startClock(plan, now) {
  return { id: String(now), plan, phase: "ready", n: 1, at: now, ran: 0, told: 0, paused: false };
}

const lengthOf = (state) =>
  state.phase === "ready" ? READY_S * 1000
    : state.phase === "round" ? state.plan.round_s * 1000
      : state.phase === "rest" ? state.plan.rest_s * 1000
        : 0;

/** How long the current phase has run, in ms. */
export const elapsed = (state, now) =>
  state.phase === "done" ? 0 : state.ran + (state.paused ? 0 : Math.max(0, now - state.at));

/** Which split segment `ms` into a round falls in, and when it ends. */
export function segmentAt(split, ms) {
  if (!split?.length) return null;
  const cycle = split.reduce((a, b) => a + b, 0) * 1000;
  if (cycle <= 0) return null;
  let t = ms % cycle;
  for (let i = 0; i < split.length; i++) {
    const len = split[i] * 1000;
    if (t < len) return { index: i, left: len - t };
    t -= len;
  }
  return { index: 0, left: split[0] * 1000 };
}

/** The round that just finished, as a draft row. */
function finished(state, endedAt, ranMs) {
  const startedAt = endedAt - ranMs;
  return {
    key: `${state.id}:${state.n}`,
    date: localISO(new Date(startedAt)),
    mode: state.plan.mode,
    seconds: Math.max(1, Math.min(900, Math.round(ranMs / 1000))),
    planned: state.plan.round_s,
    started: hm(new Date(startedAt)),
    startedAt,
    endedAt,
    card: state.plan.card,
    source: "clock",
  };
}

/**
 * Walk the clock forward to `now`. Returns `{ state, events }`; each event is
 * `{ type, at, ... }` -- `start` (a round's bell), `warn`, `split`, `end` (with
 * the finished `round`), `rest`, `rest-warn` and `done`. A paused clock does
 * not move.
 *
 * Events are emitted for every boundary crossed, however long ago, so a clock
 * reopened after an hour still logs every round. Which of them to *sound* is
 * the caller's question -- `ring.js` plays only the ones within a second or two
 * of now.
 */
export function advance(state, now) {
  const events = [];
  let s = { ...state };
  for (let guard = 0; guard < 500 && !s.paused && s.phase !== "done"; guard++) {
    const length = lengthOf(s);
    // `told` is how far into this phase events have already been reported.
    // Without it every call re-reported the warning and the splits from the
    // top of the phase -- and the clock calls this five times a second.
    const from = s.told ?? 0;
    const to = s.ran + (now - s.at);
    // The wall-clock moment the phase was `ms` in.
    const when = (ms) => s.at + (ms - s.ran);
    const warnAt = length - WARN_S * 1000;
    if ((s.phase === "round" || s.phase === "rest") && length > WARN_S * 1000 * 2
        && from < warnAt && to >= warnAt) {
      events.push({ type: s.phase === "round" ? "warn" : "rest-warn", at: when(warnAt), n: s.n });
    }
    // Each boundary between segments, cycling through `split`, up to the bell
    // (the bell is its own event). Segments are at least 3 s (`RoundCard`), so
    // this is bounded by a round's length.
    if (s.phase === "round" && s.plan.split?.length) {
      const split = s.plan.split;
      let edge = 0;
      for (let k = 0; k < 400; k++) {
        edge += Math.max(1, split[k % split.length]) * 1000;
        if (edge >= length || edge > to) break;
        if (edge > from) {
          events.push({ type: "split", at: when(edge), n: s.n, index: (k + 1) % split.length });
        }
      }
    }
    if (to < length) {
      s.told = to;
      break;
    }
    // The phase ended inside this window, at exactly this moment:
    const endedAt = when(length);
    const next = { at: endedAt, ran: 0, told: 0 };
    if (s.phase === "ready") {
      s = { ...s, ...next, phase: "round" };
      events.push({ type: "start", at: endedAt, n: s.n });
    } else if (s.phase === "round") {
      events.push({ type: "end", at: endedAt, n: s.n, round: finished(s, endedAt, length) });
      if (s.n >= s.plan.rounds) {
        s = { ...s, ...next, phase: "done" };
        events.push({ type: "done", at: endedAt });
      } else if (s.plan.rest_s > 0) {
        s = { ...s, ...next, phase: "rest" };
        events.push({ type: "rest", at: endedAt, n: s.n });
      } else {
        s = { ...s, ...next, phase: "round", n: s.n + 1 };
        events.push({ type: "start", at: endedAt, n: s.n });
      }
    } else {
      s = { ...s, ...next, phase: "round", n: s.n + 1 };
      events.push({ type: "start", at: endedAt, n: s.n });
    }
  }
  return { state: s, events };
}

/** Pause or go on. Advanced to `now` first, so a pause lands where you are. */
export function toggle(state, now) {
  const { state: s, events } = advance(state, now);
  if (s.phase === "done") return { state: s, events };
  if (s.paused) return { state: { ...s, paused: false, at: now }, events };
  return { state: { ...s, paused: true, ran: s.ran + (now - s.at), at: now }, events };
}

/** End the phase now. A round ends with what it ran (logged if it got to
 *  anything); a rest or the count-in skips straight to the next bell. */
export function skip(state, now) {
  const { state: s, events } = advance(state, now);
  if (s.phase === "done") return { state: s, events };
  const ran = elapsed(s, now);
  if (s.phase === "round") {
    if (ran >= 1000) events.push({ type: "end", at: now, n: s.n, round: finished(s, now, ran) });
    if (s.n >= s.plan.rounds) {
      events.push({ type: "done", at: now });
      return { state: { ...s, phase: "done", at: now, ran: 0, told: 0, paused: false }, events };
    }
    if (s.plan.rest_s > 0) {
      events.push({ type: "rest", at: now, n: s.n });
      return { state: { ...s, phase: "rest", at: now, ran: 0, told: 0, paused: false }, events };
    }
  }
  const next = s.phase === "ready" ? s.n : s.n + 1;
  events.push({ type: "start", at: now, n: next });
  return { state: { ...s, phase: "round", n: next, at: now, ran: 0, told: 0, paused: false }, events };
}

/** Stop the clock. A round stopped in the middle is logged if it ran long
 *  enough to be one -- `MIN_PARTIAL_S`. */
export function stop(state, now) {
  const { state: s, events } = advance(state, now);
  if (s.phase === "round") {
    const ran = elapsed(s, now);
    if (ran >= MIN_PARTIAL_S * 1000) events.push({ type: "end", at: now, n: s.n, round: finished(s, now, ran) });
  }
  if (s.phase !== "done") events.push({ type: "done", at: now });
  return { state: { ...s, phase: "done", at: now, ran: 0, told: 0, paused: false }, events };
}

/** What the screen shows at `now`. Pure; `ring.js` paints it. */
export function reading(state, now) {
  const { plan, phase, n } = state;
  const ms = elapsed(state, now);
  const length = lengthOf(state);
  const left = Math.max(0, length - ms);
  const i = Math.min(n, plan.rounds) - 1;
  const focus = plan.focus[i] ?? plan.every;
  const next = phase === "rest" || phase === "ready"
    ? { n: phase === "ready" ? n : n + 1, focus: null, holder: null }
    : null;
  if (next) {
    const j = next.n - 1;
    next.focus = plan.focus[j] ?? plan.every;
    next.holder = plan.holder[j] ?? null;
  }
  const seg = phase === "round" ? segmentAt(plan.split, ms) : null;
  return {
    phase,
    n,
    rounds: plan.rounds,
    paused: state.paused,
    left,
    length,
    warn: (phase === "round" || phase === "rest") && left <= WARN_S * 1000,
    focus: phase === "round" ? focus : null,
    holder: phase === "round" ? plan.holder[i] ?? null : null,
    every: phase === "round" && plan.focus[i] ? plan.every : null,
    segment: seg ? { name: plan.split_names[seg.index] ?? null, left: seg.left, index: seg.index } : null,
    next,
    between: phase === "rest" ? plan.between : null,
  };
}

const CLOCK_KEY = "dashboard.m.clock";

/** Persist the running clock, so a phone that discards the app mid-round
 *  reopens on the same round. A finished clock is cleared, not kept. */
export const saveClock = (state) => write(CLOCK_KEY, state && state.phase !== "done" ? state : null);

/** The clock left running, or null -- also null when it was left so long ago
 *  that nobody is still boxing (an abandoned clock would otherwise reopen at
 *  round 40 the next morning). Its finished rounds are already in the draft. */
export function loadClock(now, staleMs = 3 * 3600 * 1000) {
  const held = read(CLOCK_KEY, null);
  if (!held || !held.plan || !held.phase || held.phase === "done") return null;
  if (now - (held.at ?? 0) > staleMs) {
    write(CLOCK_KEY, null);
    return null;
  }
  return held;
}

// --- the week ----------------------------------------------------------------------
//
// The camp's week, Sunday to Saturday -- the grid `trainplan.py` keeps -- and
// summed here because this is the side that holds rounds not yet sent.

/** The Sunday that starts `dayISO`'s week. */
export function weekStart(dayISO) {
  const [y, m, d] = dayISO.split("-").map(Number);
  const date = new Date(y, m - 1, d);
  date.setDate(date.getDate() - date.getDay());
  return localISO(date);
}

const addDays = (dayISO, k) => {
  const [y, m, d] = dayISO.split("-").map(Number);
  return localISO(new Date(y, m - 1, d + k));
};

/** A queued session body's spar day, or null. Touch spars do not count --
 *  see `BoxingPanel.spar_days`. */
const sparDay = (body) =>
  body?.spars?.length || (body?.kind === "sparring" && body?.focus !== "sparring.touch")
    ? body.date : null;

/**
 * The week so far: rounds per mode and the spar days, from the laptop's last
 * answer plus every session still in the queue plus the clock's draft.
 *
 * `queued` is the session bodies not yet delivered. They are not on the
 * laptop's count -- the queue drops an entry only once a panel that includes
 * it has come back -- so adding them cannot count a round twice.
 */
export function week(boxing, queued, draft, todayISO) {
  const start = weekStart(todayISO);
  const end = addDays(start, 6);
  const inWeek = (day) => day >= start && day <= end;
  const counts = Object.fromEntries(MODES.map((m) => [m.value, 0]));
  for (const [day, byMode] of Object.entries(boxing?.rounds_by_day ?? {})) {
    if (!inWeek(day)) continue;
    for (const [mode, n] of Object.entries(byMode)) if (mode in counts) counts[mode] += n;
  }
  const sparDays = new Set((boxing?.spar_days ?? []).filter(inWeek));
  for (const body of queued) {
    if (!inWeek(body.date)) continue;
    for (const r of body.rounds ?? []) if (r.mode in counts) counts[r.mode] += 1;
    const day = sparDay(body);
    if (day) sparDays.add(day);
  }
  for (const r of draft) if (inWeek(r.date) && r.mode in counts) counts[r.mode] += 1;

  const days = [...sparDays].sort();
  const running = days.filter((day, i) => i > 0 && addDays(days[i - 1], 1) === day);
  const max = boxing?.spar_max ?? 3;
  return {
    start,
    end,
    counts,
    punching: MODES.filter((m) => m.value !== "rope").reduce((a, m) => a + counts[m.value], 0),
    spars: days,
    sparMax: max,
    over: days.length > max,
    running,
    sparredYesterday: sparDays.has(addDays(todayISO, -1)),
    sparredToday: sparDays.has(todayISO),
  };
}

/** Whether yesterday was a spar day, from anything this phone knows -- the
 *  laptop's fortnight, or a sparring session still in the queue. The feel tab
 *  asks about headache and neck the morning after, ping or no ping. */
export function sparredYesterday(boxing, queued, todayISO) {
  const y = addDays(todayISO, -1);
  return (boxing?.spar_days ?? []).includes(y) || queued.some((body) => sparDay(body) === y);
}

// --- the spar card -------------------------------------------------------------------

/** An empty spar card. */
export const blankSpar = () => ({
  opponent: "", strength: null, rounds: null, round_s: null, rounds_source: "typed",
  offense: null, defense: null, cardio: null, head: null, film: "", note: "",
});

/** The card as a `SparEntry`, or the names of what is missing. Name, film and
 *  note are optional; the rest is the card. */
export function sparEntry(card) {
  const missing = [];
  for (const field of ["strength", "rounds", "round_s", "offense", "defense", "cardio", "head"]) {
    if (card[field] == null || card[field] === "") missing.push(field);
  }
  if (!filmOk(card.film)) missing.push("film");
  if (missing.length) return { missing };
  const entry = {
    strength: card.strength,
    rounds: card.rounds,
    round_s: card.round_s,
    rounds_source: card.rounds_source === "clock" ? "clock" : "typed",
    offense: card.offense,
    defense: card.defense,
    cardio: card.cardio,
    head: card.head,
  };
  const name = String(card.opponent ?? "").trim().slice(0, 40);
  if (name) entry.opponent = name;
  const film = String(card.film ?? "").trim();
  if (film) entry.film = film;
  const note = String(card.note ?? "").trim().slice(0, 200);
  if (note) entry.note = note;
  return { entry };
}

/** Whether anything on the card has been touched -- an untouched card under a
 *  sparring session is not a spar card the session has to wait for. */
export const sparTouched = (card) =>
  Object.entries(card).some(([k, v]) => k !== "rounds_source" && v != null && v !== "");
