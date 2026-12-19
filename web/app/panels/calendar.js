// The week.
//
// Was a small card holding two flat lists — "today" and "this week", the
// second of which contained the first, because the server asked gcalcli for
// today and then for today-plus-seven. Neither list said when anything was,
// only what order it came in, and nothing on it said which calendar an event
// belonged to because the API had never been asked for one.
//
// It is now the hero of the home tab, drawn the way a week is drawn: seven
// columns, an hour ruler down the side, and a block whose height is how long
// the thing takes. That last part is the whole argument for the rewrite — a
// list can tell you that you have four things on Wednesday, but only a grid
// tells you they are stacked between 9 and noon and that the afternoon is
// free.
//
// Two pieces here are less obvious than they look, and both are noted where
// they happen: the window is computed from the day's own events rather than
// running 00:00–24:00, and colliding events are packed into sub-columns.

import * as api from "../api.js";
// The arithmetic of drawing a day to scale — packing, the window, the hue
// table, the two clock conversions. It lived here and moved to `dayplan.js`
// when the phone's schedule screen became the same picture of one day: that
// module imports nothing, which is what lets it into the phone's offline
// shell, and this one imports five things that must never go near it.
//
// Re-exported below rather than merely used, because `hueMap` is what the todo
// panel colours its subjects with and `pack`/`windowFor`/`outsiders` are what
// `calendar.test.js` asserts against. Both were this file's public surface
// before there was a second client.
import {
  clock, dayWindow, HUES, hueMap, outsiders, pack, timedEvent,
} from "../dayplan.js";
import { el, mount } from "../dom.js";
import { feedStamp, refreshAfter } from "../freshness.js";
import { openCalendarHelp } from "../modals/calhelp.js";
import { get as getPanel, rerender } from "../panel.js";
import { duration, figure, milesInput, parseMiles, readQuota } from "../quotas.js";
import { put, store } from "../store.js";
import { toast } from "../ui.js";

export { hueMap, outsiders, pack };

const DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split(" ");

// --- how much of the day is drawn to scale ----------------------------------
//
// These four numbers are the whole of the calendar's height, and they are
// grouped here so the decision is one place and reversible in one edit. What
// they replaced was a window that *grew*: it started at 8am–9pm and then
// widened to cover whatever the week actually contained, so a single 11:30pm
// event made every day on screen 16 hours tall and pushed the rest of the home
// tab under the fold. The page got longer the busier the week was, which is
// exactly backwards.
//
// The window is now fixed. Events outside it are not dropped — see
// `outsiders` below and the two strips the grid grew for them — they simply
// stop being drawn to scale, which is the right trade for a 7am gym session
// against thirteen hours of empty grid.
//
// To go back to the old behaviour: set CLAMP to false. `windowFor` then
// widens as it used to and both strips come up empty, because nothing falls
// outside a window that has stretched to fit.
const CLAMP = true;
const DEFAULT_OPEN = 8 * 60;
const DEFAULT_CLOSE = 20 * 60;

// The grid's height is this times the drawn window. At 0.9 the old
// 8am–9pm week was 700px before the legend and the box under it; at 0.42 a
// clamped twelve hours is ~300px, which is an hour to a line and a bit of
// text — readable as a week, and small enough that the year-so-far heatmap
// below it is on the same screen.
const PX_PER_MIN = 0.42;

// The height at which an event has room for a second line. Derived from the
// scale rather than fixed in minutes, because the question is how many pixels
// the block has and a minutes threshold silently means something different
// every time PX_PER_MIN moves.
const TWO_LINE_PX = 34;

const isoOf = (date) => api.localISO(date);

function parseISO(iso) {
  // Not `new Date(iso)`: that parses a bare date as UTC and then renders it in
  // local time, which moves every event back a day west of Greenwich.
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d);
}

/**
 * The drawn window, under this panel's own policy.
 *
 * `dayWindow` does the arithmetic and takes no view; the three constants at
 * the head of this file are the view. Exported because which events fall
 * outside the window is the other half of the same decision, and both halves
 * have to agree about where the edges are — `calendar.test.js` asserts them
 * together for that reason.
 */
export const windowFor = (timed) =>
  dayWindow(timed, { open: DEFAULT_OPEN, close: DEFAULT_CLOSE, clamp: CLAMP });

export default {
  id: "cal",
  // No heading. `.cal-head` below already names the week on screen, and a 21px
  // "week" above it was a second title for the same thing. See panel.js.
  title: "",
  tab: "home",
  slot: "hero",
  hero: true,
  live: true,

  // Which week is on screen, as an offset from the one containing today. Held
  // on the panel rather than in the store because nothing else in the app has
  // an opinion about it, and a redraw from the live timer must not silently
  // put you back on this week while you are reading next week's.
  offset: 0,

  // --- the weeks already fetched, by offset ---------------------------------
  //
  // The server has cached a week all along (`Feeds.cached("calendar:<start>")`)
  // and that cache is real — but it expires in five minutes and it sits on the
  // far side of an HTTP round trip that ends in a `gcalcli agenda` subprocess,
  // through WSL here. So paging back to the week you were reading ninety
  // seconds ago paid for it again, and the arrows felt like loading rather
  // than like turning a page.
  //
  // These weeks are held on the client too. A hit paints synchronously and
  // *then* asks the server whether it was still right; a miss is the old
  // behaviour exactly. Nothing is ever drawn that was not fetched — this is a
  // cache of answers, never a guess at one.
  weeks: new Map(),

  // One request per offset, however many callers want it. `prefetch` and a
  // keypress on `›` reach for the same week constantly, and without this they
  // would be two subprocesses for one answer.
  inflight: new Map(),

  // The date the map is keyed against. `offset` counts weeks from *today*, so
  // every key in it means a different week after midnight — see `expire`.
  anchor: null,

  // Bumped by `forget`. A fetch in flight when the calendar is written to
  // would otherwise resolve afterwards and put the week as it was *before* the
  // write back into the map.
  epoch: 0,

  // Whether the first, wider warm-up has happened. See `prefetch`.
  warmed: false,

  // --- writes not yet confirmed ---------------------------------------------
  //
  // A write to Google is a gcalcli subprocess through WSL, and then a second
  // one to read the week back — a few seconds in which the grid used to show
  // the week as it was before you pressed Enter. Now the write is drawn the
  // moment it is asked for: `stage` puts it over whatever week is in hand,
  // `paint` draws it (dimmed until confirmed), and `settle` takes it off again
  // once a week fetched *after* the write is in the map.
  //
  // This is a guess at an answer, which the map above is careful never to
  // hold, so it is kept apart from the map: a staged write is never cached,
  // never survives `forget`'s refetch for longer than the refetch takes, and
  // a failed write is unstaged and the grid goes back to what the server said.
  //
  // `add` is events to draw; `hide` is events to stop drawing (a ticked or a
  // moved todo). Both are matched on date + title + calendar — the same three
  // things `delete_calendar_event` looks an event up by.
  staged: new Map(),
  stageSeq: 0,

  stage({ add = [], hide = [] } = {}) {
    const token = ++this.stageSeq;
    this.staged.set(token, { add, hide });
    this.repaint();
    return token;
  },

  /** A write that failed: draw the week the server last described. */
  unstage(token) {
    if (token != null && this.staged.delete(token)) this.repaint();
  },

  /**
   * A write that landed: fetch the week again, *then* drop the guess.
   *
   * In that order so the screen goes from guess to answer in one paint rather
   * than guess, nothing, answer — the gap being a whole `gcalcli agenda`.
   */
  async settle(token) {
    if (token == null) return;
    this.forget();
    try {
      await this.load(this.offset);
    } catch {
      /* the render below reports it, the way any failed week is reported */
    }
    this.staged.delete(token);
    rerender("cal");
  },

  /** Repaint the week on screen with whatever is staged — no fetch. */
  repaint() {
    const week = this.weeks.get(this.offset);
    if (week && this.node?.isConnected) this.paint(this.node, week);
  },

  async render(node) {
    // The add box outlives the render, and has to. Building a fresh one each
    // time threw away whatever was half-typed the moment the five-minute live
    // refresh landed.
    this.box ??= quickAdd(this, node);
    const box = this.box;
    const focus = box.focusState();
    this.expire();

    const held = this.weeks.get(this.offset);
    if (held) {
      // The whole point of the map: a week you have already looked at costs a
      // paint rather than a subprocess. Then ask the server whether it was
      // still right — see `revalidate`, which redraws only if it was not.
      this.paint(node, held, focus);
      this.revalidate(node, this.offset, held);
      this.prefetch();
      return refreshAfter(held.feed);
    }

    // Shown on the first paint only. Replacing the week with a one-line
    // placeholder on *every* render collapsed the card to a sliver and sprang
    // it back — on every add, every page of the arrows, and every five-minute
    // refresh. The week already on screen is a better thing to look at while
    // the next one loads than the word "loading", and the swap below is one
    // synchronous replace, so nothing flickers between them.
    if (!node.querySelector(".cal")) {
      mount(node, el("div.faint", { text: "loading the week…" }));
    }

    let week;
    try {
      week = await this.load(this.offset);
    } catch (error) {
      // Handled rather than thrown: the harness's error card would replace the
      // whole panel, and the add box is how you fix the thing that is broken.
      mount(node,
        el("div.err", { text: `calendar: ${error.message}` }),
        el("div.row", null, el("button", { text: "retry", onclick: () => this.render(node) })),
        box.node,
      );
      box.restoreFocus(focus);
      return;
    }

    this.paint(node, week, focus);
    this.prefetch();
    return refreshAfter(week.feed);
  },

  // --- the cache ------------------------------------------------------------

  /**
   * Fetch one week, remember it, and never ask for the same one twice at once.
   *
   * The de-duplication is not a micro-optimisation: `prefetch` and a keypress
   * on `›` reach for the same neighbouring week constantly, and each miss is a
   * `gcalcli agenda` subprocess on the far side of WSL.
   */
  load(offset) {
    const already = this.inflight.get(offset);
    if (already) return already;

    const epoch = this.epoch;
    const request = api
      .get("/api/calendar", { date: api.today(), weeks: offset })
      .then((week) => {
        // Dropped on the floor if the calendar has been written to since this
        // was asked for. What came back is the week as it was *before* the
        // write, and putting that in the map is how a just-added event
        // disappears again a second later.
        if (epoch === this.epoch) this.weeks.set(offset, week);
        return week;
      })
      .finally(() => {
        // Only if it is still this request's slot. `forget` clears the map,
        // and a newer request for the same offset may already have claimed it.
        if (this.inflight.get(offset) === request) this.inflight.delete(offset);
      });

    this.inflight.set(offset, request);
    return request;
  },

  /**
   * Ask again for a week that was painted from the map, and redraw only if the
   * answer moved.
   *
   * Unconditionally repainting would take the week out from under a screen
   * someone is reading, five minutes at a time, to replace it with the same
   * seven columns — which is exactly the flicker the loading placeholder was
   * narrowed to avoid. What *does* always move is the `as of` stamp, and that
   * is patched in place below rather than being a reason to redraw the grid.
   */
  revalidate(node, offset, held) {
    this.load(offset)
      .then((fresh) => {
        if (this.offset !== offset || !node.isConnected) return;
        if (!sameWeek(held, fresh)) return void this.paint(node, fresh);
        const stamp = node.querySelector(".stamp");
        if (stamp) stamp.replaceWith(feedStamp(fresh.feed) ?? stamp);
      })
      // A failed revalidation leaves what is on screen alone. It is a week
      // that was fetched successfully once; an unreachable gcalcli is not a
      // reason to replace it with an error card.
      .catch(() => {});
  },

  /**
   * Warm the weeks either side of the one on screen.
   *
   * Wider on the first pass than afterwards. The two extra calls at boot are
   * paid while you are reading the week you asked for, and they are what makes
   * stepping through a month feel like paging rather than loading; once that
   * is done, one either side is enough to stay ahead of the arrows.
   */
  prefetch() {
    const spread = this.warmed ? [-1, 1] : [-1, 1, -2, 2];
    this.warmed = true;
    for (const delta of spread) {
      const offset = this.offset + delta;
      if (this.weeks.has(offset) || this.inflight.has(offset)) continue;
      // A neighbour that cannot be fetched is the neighbour's problem. It must
      // never put an error card over a week that is already drawn — page onto
      // it and the failure is reported then, loudly, by `render`.
      this.load(offset).catch(() => {});
    }
  },

  /**
   * Throw the map away. Called after anything that writes to Google.
   *
   * `Feeds.add_calendar_event` already invalidates every cached window on the
   * server; this is the same statement made on this side of the wire, and
   * without it the client would faithfully redraw the week from before the
   * event was added.
   */
  forget() {
    this.weeks.clear();
    this.inflight.clear();
    this.epoch += 1;
  },

  /** Every key is an offset from *today*, so none of them survive midnight. */
  expire() {
    const today = api.today();
    if (this.anchor === today) return;
    this.anchor = today;
    this.forget();
  },

  /** Draw a week that is already in hand. Synchronous, and the only painter. */
  paint(node, week, focus = this.box.focusState()) {
    const box = this.box;
    const start = parseISO(week.start);
    const days = [...Array(week.days)].map((_, i) => {
      const date = new Date(start);
      date.setDate(date.getDate() + i);
      return date;
    });

    const hues = hueMap(week.calendars.map((c) => c.name));

    const byDay = new Map(days.map((d) => [isoOf(d), { allDay: [], timed: [] }]));
    const events = withStaged(week.events, this.staged);
    for (const event of events) {
      const bucket = byDay.get(event.date);
      if (!bucket) continue;
      // An event with no end, or one ending before it starts (a span that
      // crossed midnight), still has to occupy something — `timedEvent` is
      // where that guess is made, once, for both clients.
      if (!event.start) bucket.allDay.push(event);
      else bucket.timed.push(timedEvent(event));
    }

    const [open, close] = windowFor([...byDay.values()].flatMap((b) => b.timed));

    // Everything outside the drawn window, per day, worked out once and used
    // three times: the grid draws `inside`, and the two strips draw the rest.
    const split = new Map(
      days.map((d) => [isoOf(d), outsiders(byDay.get(isoOf(d)).timed, open, close)]),
    );
    const anyBefore = [...split.values()].some((s) => s.before.length);
    const anyAfter = [...split.values()].some((s) => s.after.length);

    /** One edge strip: a row of seven cells, each a line of chips. */
    const strip = (which, label) =>
      [
        el(`div.cal-edge-gutter.cal-edge-${which}`, { text: label }),
        ...days.map((date) =>
          el(`div.cal-edge.cal-edge-${which}`, null,
            ...split.get(isoOf(date))[which].map((event) => chip(event, hues, clock(event.from))),
          ),
        ),
      ];

    mount(node,
      header(this, node, days),
      // This week only: the done half is the server's, and it knows one week.
      this.offset === 0 ? quotaStrip(this, store.state?.quotas, events) : null,
      el("div.cal-scroll", null,
        el("div.cal",
          {
            // The px-per-minute scale lives here, not in the stylesheet: the
            // hour gridlines are a CSS gradient and would drift out of step
            // with the event positions the moment the two disagreed.
            style: [
              `--cal-height:${(close - open) * PX_PER_MIN}px`,
              `--cal-hour:${60 * PX_PER_MIN}px`,
              `--cal-days:${week.days}`,
            ].join(";"),
          },
          el("div.cal-corner"),
          ...days.map((date) => dayHead(date)),
          el("div.cal-allday-gutter", { text: "all-day" }),
          ...days.map((date) =>
            el("div.cal-allday", null,
              ...byDay.get(isoOf(date)).allDay.map((event) => chip(event, hues)))),
          // The two strips are present only on weeks that need them, so a week
          // that starts at nine and ends at six is the plain grid it was — the
          // clamp costs nothing on the days it is not doing anything.
          ...(anyBefore ? strip("before", `before ${hourLabel(open)}`) : []),
          el("div.cal-ruler", null, ...ruler(open, close)),
          ...days.map((date) =>
            column(split.get(isoOf(date)).inside, date, open, close, hues)),
          ...(anyAfter ? strip("after", `after ${hourLabel(close)}`) : []),
        ),
      ),
      legend(week.calendars, hues),
      box.node,
      feedStamp(week.feed),
    );
    // `mount` detaches every child before re-appending, and detaching an input
    // blurs it — so a refresh that fired while you were typing would leave the
    // text in place and the caret nowhere.
    box.restoreFocus(focus);
  },
};

/**
 * Whether two fetches of the same week say the same thing.
 *
 * Deliberately not a comparison of the whole payload: `feed.fetched_at` moves
 * on every real fetch, so including it would make every revalidation a
 * difference and every difference a redraw. What is compared is what is drawn.
 */
/** The same event, by the three things Google is asked to find it by. */
export const sameEvent = (a, b) =>
  a.date === b.date && a.title === b.title && (a.calendar ?? "") === (b.calendar ?? "");

/**
 * The week's events with every unconfirmed write drawn over them.
 *
 * A staged add that the fetched week already holds is dropped rather than
 * drawn twice: that is the write having landed before its own `settle` got
 * round to unstaging it, which is the normal case for two adds in a row.
 * Hides apply to staged adds as well as fetched events, so a todo moved and
 * then ticked before either is confirmed does not linger on its new day.
 */
export function withStaged(events, staged) {
  if (!staged.size) return events;
  const ops = [...staged.values()];
  const hides = ops.flatMap((op) => op.hide);
  const hidden = (event) => hides.some((h) => sameEvent(event, h));
  const out = events.filter((event) => !hidden(event));
  for (const ghost of ops.flatMap((op) => op.add)) {
    if (hidden(ghost) || out.some((event) => sameEvent(event, ghost))) continue;
    out.push({ ...ghost, pending: true });
  }
  return out;
}

function sameWeek(a, b) {
  return (
    a.start === b.start &&
    a.days === b.days &&
    JSON.stringify(a.events) === JSON.stringify(b.events) &&
    JSON.stringify(a.calendars) === JSON.stringify(b.calendars)
  );
}

function header(panel, node, days) {
  const first = days[0];
  const last = days[days.length - 1];
  const span = first.getMonth() === last.getMonth()
    ? `${MONTHS[first.getMonth()]} ${first.getDate()}–${last.getDate()}`
    : `${MONTHS[first.getMonth()]} ${first.getDate()} – ${MONTHS[last.getMonth()]} ${last.getDate()}`;

  const go = (delta) => {
    panel.offset += delta;
    panel.render(node);
  };
  return el("div.cal-head", null,
    el("div.cal-span", { text: `${span}, ${first.getFullYear()}` }),
    el("div.row", null,
      // The box's cheat sheet: routing words, dates, todo, and the aliases.
      el("button.ghost", {
        text: "?",
        title: "cheat sheet for the box",
        "aria-label": "how the box works",
        onclick: openCalendarHelp,
      }),
      el("button.ghost", { text: "‹", title: "previous week", onclick: () => go(-1) }),
      el("button.ghost", {
        text: "today",
        disabled: panel.offset === 0,
        onclick: () => {
          panel.offset = 0;
          panel.render(node);
        },
      }),
      el("button.ghost", { text: "›", title: "next week", onclick: () => go(1) }),
    ),
  );
}

/** Whether the miles card is open to its runs. Module state, like the goals
 *  board's open rows: a save repaints the grid, and a list that snapped shut
 *  under the number you just typed would be a card that fights you. */
let runsOpen = false;

/**
 * The week's quotas, one line: `LIFT 1 / 3 · 3 on cal`.
 *
 * Done comes from the server, placed is counted off the week on screen — see
 * `quotas.js`. Red when what is done plus what is still placed ahead cannot
 * reach the target, which is the Sunday-night question: is the week placed?
 *
 * The miles card is a button: it opens, under the line, to this week's runs,
 * each distance an input for the treadmill's own figure — the FR165 guesses
 * treadmill distance from the wrist and guesses short.
 */
function quotaStrip(panel, week, events) {
  if (!week?.quotas?.length) return null;
  const today = api.today();
  const runs = week.runs ?? [];
  const cards = week.quotas.map((quota) => {
    const read = readQuota(quota, events, today);
    const unit = quota.unit ? ` ${quota.unit}` : "";
    const untimed = quota.untimed ? ` +${quota.untimed} untimed` : "";
    const edited = quota.key === "miles" && runs.some((r) => r.override_mi != null);
    const body = [
      el("span.quota-k", { text: quota.key }),
      el("span.quota-v", null,
        el("b", { text: figure(quota.done, quota.unit) }),
        ` / ${figure(quota.target, quota.unit)}${unit}${untimed}`,
      ),
      el("span.quota-p", { text: `${read.onCal} on cal${edited ? " · edited" : ""}` }),
    ];
    const cls = `.quota${read.full ? ".full" : ""}${read.short ? ".short" : ""}`;
    const title = quota.keywords.length ? `on cal: titles starting ${quota.keywords.join(", ")}` : "";
    if (quota.key !== "miles") return el(`div${cls}`, { title }, ...body);
    return el(`button${cls}.quota-open${runsOpen ? ".open" : ""}`, {
      title: runsOpen ? "close the week's runs" : "the week's runs — type a treadmill's distance",
      "aria-expanded": runsOpen ? "true" : "false",
      onclick: () => {
        runsOpen = !runsOpen;
        panel.repaint();
      },
    }, ...body);
  });
  return [
    el("div.quotas.cal-quotas", null, ...cards),
    runsOpen ? runList(panel, runs) : null,
  ];
}

/** The miles card, opened: one row a run, its distance typed over. */
function runList(panel, runs) {
  if (!runs.length) return el("div.cal-runs.faint.small", { text: "no runs this week" });
  const save = async (run, miles) => {
    try {
      put("quotas", await api.post("/api/watch/distance", { activity_id: run.id, miles }));
      panel.repaint();
    } catch (error) {
      toast(`distance not saved: ${error.message}`);
    }
  };
  return el("div.cal-runs", null,
    ...runs.map((run) => {
      const day = parseISO(run.date);
      const input = el("input.cal-run-mi", {
        type: "number",
        step: "0.01",
        min: "0",
        value: milesInput(run),
        placeholder: "mi",
        "aria-label": `miles for the ${run.date} run`,
      });
      const set = () => {
        const miles = parseMiles(input.value);
        if (miles == null) return toast("distance: a number of miles, 0 to 300");
        save(run, miles);
      };
      input.addEventListener("keydown", (event) => {
        if (event.key === "Enter") set();
      });
      const edited = run.override_mi != null;
      return el(`div.cal-run${edited ? ".edited" : ""}`, null,
        el("span.cal-run-day", { text: `${DAY_NAMES[(day.getDay() + 6) % 7]} ${day.getDate()}` }),
        el("span.cal-run-type", { text: run.treadmill ? "treadmill" : "outdoor" }),
        el("span.cal-run-time", { text: duration(run.seconds) }),
        el("span.cal-run-in", null, input, " mi"),
        el("button.tiny.cal-run-save", { text: "save", onclick: set }),
        edited
          ? el("span.cal-run-note", null,
            el("span", {
              text: "(edited)",
              title: `watch: ${run.watch_mi == null ? "no distance" : `${run.watch_mi} mi`}`,
            }),
            el("button.tiny", {
              text: "×",
              title: "clear — the watch's figure counts again",
              "aria-label": "clear the typed distance",
              onclick: () => save(run, null),
            }),
          )
          : null,
      );
    }),
  );
}

function dayHead(date) {
  const today = isoOf(date) === api.today();
  return el(`div.cal-day-head${today ? ".is-today" : ""}`, null,
    el("span.cal-dow", { text: DAY_NAMES[(date.getDay() + 6) % 7] }),
    el("span.cal-dom", { text: String(date.getDate()) }),
  );
}

function ruler(open, close) {
  const rows = [];
  for (let m = open; m < close; m += 60) {
    rows.push(el("div.cal-hour", {
      style: `top:${(m - open) * PX_PER_MIN}px`,
      text: clock(m),
    }));
  }
  return rows;
}

/**
 * One day's column. `timed` is already the events the grid can draw — the ones
 * lying wholly outside the window went to the strips before this was called.
 *
 * What is left can still *overlap* an edge, and those are clamped to it: a 7:30
 * session on an 8am window starts at the top of the column and is drawn half an
 * hour shorter than it is. Drawing it at a negative offset would put it behind
 * the day headings, and moving it to a strip would exile an event that is
 * mostly on screen.
 */
function column(timed, date, open, close, hues) {
  const today = isoOf(date) === api.today();
  const blocks = pack(timed).map((event) => {
    const width = 100 / event.of;
    const from = Math.max(event.from, open);
    const to = Math.min(event.to, close);
    const short = (to - from) * PX_PER_MIN < TWO_LINE_PX;
    return el(`div.cal-event${short ? ".is-short" : ""}${event.pending ? ".is-pending" : ""}`, {
      style: [
        `top:${(from - open) * PX_PER_MIN}px`,
        `height:${(to - from) * PX_PER_MIN}px`,
        `left:${event.column * width}%`,
        `width:calc(${width}% - 2px)`,
        `--hue:${hues.get(event.calendar) ?? HUES[0]}`,
      ].join(";"),
      title: `${event.title}\n${clock(event.from)}–${clock(event.to)}\n${event.calendar}`,
    },
      el("span.cal-event-time", { text: clock(event.from) }),
      el("span.cal-event-title", { text: event.title }),
    );
  });

  return el(`div.cal-col${today ? ".is-today" : ""}`, null,
    ...blocks,
    today ? nowLine(open, close) : null,
  );
}

/**
 * The line across today. Absent from every other column — it would be a lie —
 * and absent outside the drawn window, on the same argument: at seven in the
 * morning a line pinned to the 8am edge would be claiming it is eight.
 */
function nowLine(open, close) {
  const now = new Date();
  const mins = now.getHours() * 60 + now.getMinutes();
  if (mins < open || mins > close) return null;
  return el("div.cal-now", { style: `top:${(mins - open) * PX_PER_MIN}px` });
}

/**
 * One event as a line of text rather than a block.
 *
 * Used by the all-day gutter, which has no time to show, and by the two edge
 * strips, which do — an event that has given up its position on the grid has
 * to say when it is in words, or the strip is a list of things happening at
 * some unspecified point in the evening.
 */
function chip(event, hues, at = null) {
  return el(`span.cal-chip${event.pending ? ".is-pending" : ""}`, {
    style: `--hue:${hues.get(event.calendar) ?? HUES[0]}`,
    title: at
      ? `${event.title}\n${at}\n${event.calendar}`
      : `${event.title}\n${event.calendar}`,
  },
    at ? el("span.cal-chip-at", { text: at }) : null,
    el("span", { text: event.title }),
  );
}

/** `8am` — a window edge, said the way the ruler says its hours. */
const hourLabel = (mins) => clock(mins);

function legend(calendars, hues) {
  return el("div.cal-legend", null,
    ...calendars.map((cal) =>
      el("span.cal-key", { style: `--hue:${hues.get(cal.name)}` }, el("i"), cal.name)),
  );
}

// --- the add box -----------------------------------------------------------
//
// One box, and it writes two kinds of thing. Typing resolves a preview
// server-side — the same parse, the same aliases and the same routing the
// write will use, so what is drawn under the box is what is about to happen.
//
// It is a textarea rather than an input because the case it has to be good at
// is a semester's reading list arriving in one paste. Every line previews
// independently, Ctrl+Enter commits the batch, and the lines that could not be
// written stay behind with their errors while the rest disappear — one typo in
// forty lines must not cost the other thirty-nine.
//
// The calendar is read off the words typed — `\event`, a "quoted" name,
// `\gym`, a class, an exam word — and nothing else. There was a dropdown with
// a trained `auto`; it guessed wrong often enough to be scrapped (2026-11-09).
// See `todo.route` for the order, and the `?` in the header for the sheet.

// Which word decided the calendar, in the preview's own words.
const SOURCE_LABEL = {
  event: "\\event",
  quoted: "quoted",
  gym: "\\gym",
  exam: "class + exam",
  class: "class",
  default: "default",
  // Nothing decided a calendar, because the line does not want one.
  todo: "undated",
};

/** One previewed line: what it will write, or why it will not. */
function previewLine(line) {
  if (line.error) {
    return el("div.cal-pv.bad", null,
      el("span.cal-pv-raw", { text: line.raw }),
      el("span.cal-pv-warn", { text: line.error }),
    );
  }

  // A `todo` line has no date and no calendar, because it writes no event.
  // Both halves are stated rather than left blank: "no day" where the day goes,
  // and "not on the calendar" where the target does — a line that quietly
  // showed neither would look like a line that had failed to parse.
  const day = line.undated ? "no day" : (() => {
    const date = parseISO(line.date);
    return `${DAY_NAMES[(date.getDay() + 6) % 7]} ${MONTHS[date.getMonth()]} ${date.getDate()}`;
  })();
  const when = line.undated ? "no date" : line.start ? `${line.start}–${line.end}` : "all day";

  return el("div.cal-pv", null,
    // Whether an alias fired is drawn first and always, in one of two states.
    // That is the whole point of it: a subject you forgot to abbreviate and one
    // you misspelled both look like plain text, and the difference is only
    // visible if the absence is shown as loudly as the presence.
    line.aliases.length
      ? el("span.cal-alias.hit", { text: line.aliases.map((a) => a.key).join(" ") })
      : el("span.cal-alias.miss", { text: "—", title: "no alias in this line" }),
    el("span.cal-pill", {
      class: line.undated ? "none" : "",
      text: line.calendar ?? "not on the calendar",
    }),
    el("span.cal-pv-title", { text: line.title }),
    el("span.cal-pv-when", {
      text: line.recurrence ? `${day} · ${when} · ${line.recurrence}` : `${day} · ${when}`,
    }),
    line.is_todo ? el("span.cal-kind", { text: "todo" }) : null,
    el("span.cal-pv-src", { text: SOURCE_LABEL[line.source] ?? line.source }),
    line.warning ? el("span.cal-pv-warn", { text: line.warning }) : null,
  );
}

/** What the grid will draw for a written line, before Google has it. */
function ghostEvents(lines) {
  return lines
    .filter((line) => line.calendar && !line.undated)
    .flatMap((line) => (line.dates.length ? line.dates : [line.date]).map((date) => ({
      date,
      start: line.start ?? null,
      end: line.end ?? null,
      title: line.title,
      calendar: line.calendar,
    })));
}

/**
 * What the owed list will draw for a written line. The subject is read back
 * off the title (`todo.item_first` writes it as a ` — Subject` suffix), else
 * off the first alias — close enough for the second it is on screen.
 */
function ghostTodos(lines) {
  return lines
    .filter((line) => line.is_todo || line.undated)
    .flatMap((line) => {
      const subject = line.title.match(/ — (.+)$/)?.[1] ?? line.aliases[0]?.name ?? null;
      const dates = line.undated ? [null] : line.dates.length ? line.dates : [line.date];
      return dates.map((date) => ({
        title: line.title,
        subject,
        due_date: date,
        start: line.start ?? null,
        done: false,
      }));
    });
}

function quickAdd(panel, node) {
  const input = el("textarea.cal-input", {
    placeholder: "os reading 4 due thursday   ·   ? for the cheat sheet",
    spellcheck: false,
    autocomplete: "off",
    rows: 1,
  });
  const preview = el("div.cal-preview");
  const wrap = el("div.cal-add", null, input, preview);

  let lines = [];
  // The text `lines` is a reading of. A commit draws the write from `lines`
  // before the server has done it, so it has to know they describe the box as
  // it is now and not as it was three keystrokes ago.
  let readFor = "";
  let timer = null;
  let sequence = 0;

  /** Open while it holds anything, so a half-typed line cannot fold away. */
  const markFilled = () => wrap.classList.toggle("filled", input.value.trim() !== "");

  /**
   * Grow with the content. A one-line box that scrolls hides the paste.
   *
   * A zero measurement means there is no layout to measure — the panel is on a
   * hidden tab, or the title screen is still up — and writing it back would
   * pin the box shut at `height: 0` for the rest of the session, since nothing
   * re-measures until the next keystroke. Left alone, it keeps the `rows`
   * height CSS gave it and fits itself on the first key typed into it.
   */
  const fit = () => {
    input.style.height = "auto";
    const wanted = input.scrollHeight;
    if (wanted > 0) input.style.height = `${Math.min(wanted, 260)}px`;
  };

  const draw = () => {
    input.classList.toggle("has-alias", lines.some((l) => l.aliases.length));
    input.classList.toggle("bad", lines.some((l) => l.error));
    if (!lines.length) return void mount(preview);
    mount(preview, ...lines.map(previewLine));
  };

  const resolve = async () => {
    const text = input.value.trim();
    const mine = ++sequence;
    if (!text) {
      lines = [];
      readFor = "";
      draw();
      return;
    }
    try {
      const got = await api.postRaw("/api/calendar/preview", { text, today: api.today() });
      // A slower earlier keystroke must not overwrite a newer answer.
      if (mine !== sequence) return;
      lines = got.lines;
      readFor = text;
      draw();
    } catch (error) {
      if (mine !== sequence) return;
      lines = [];
      readFor = null;
      mount(preview, el("span.cal-pv-warn", { text: error.message }));
    }
  };

  input.addEventListener("input", () => {
    fit();
    markFilled();
    clearTimeout(timer);
    // Long enough that typing a sentence is one round trip rather than thirty,
    // short enough that stopping to look shows an answer immediately.
    timer = setTimeout(resolve, 220);
  });

  /**
   * Put lines the server would not write back in the box, above anything typed
   * since. They were cleared out optimistically, so this is the only place
   * the words still exist — losing them would be losing the paste.
   */
  const giveBack = (failed) => {
    const current = input.value.trim();
    const back = failed.map((line) => line.raw).join("\n");
    // Whatever was typed meanwhile keeps its reading if it had one; if it did
    // not, the debounce already pending will read the whole box again.
    const known = readFor === current ? lines : [];
    input.value = current ? `${back}\n${current}` : back;
    lines = [...failed, ...known];
    readFor = readFor === current ? input.value.trim() : null;
    fit();
    markFilled();
    draw();
    const why = failed.find((line) => line.error)?.error;
    toast(`${failed.length} line${failed.length === 1 ? "" : "s"} not added${why ? ` — ${why}` : ""}`);
  };

  /**
   * Write the box — drawn first, sent second.
   *
   * The write is a gcalcli subprocess per event and then a fresh read of the
   * week, which used to be seconds of a greyed-out box. Every line the preview
   * has already read as writable is now taken out of the box and drawn on the
   * grid (and in the owed list) at once, dimmed, and the request goes behind
   * it. The lines the preview refused stay in the box, as before. A line the
   * *server* then refuses — gcalcli down, a quoted calendar it could not check
   * while previewing — is put back in the box and said in a toast.
   *
   * The box is never disabled, so the next line can be typed while the last
   * one is still being written.
   */
  const commit = async () => {
    const text = input.value.trim();
    if (!text) return;
    // Enter can arrive before the debounce has fired, so a fast typist must
    // still write the events a slow one would have written — read it now.
    clearTimeout(timer);
    if (readFor !== text) {
      input.readOnly = true;
      await resolve();
      input.readOnly = false;
      // The read failed (its error is under the box) or did not describe this
      // text. Either way there is nothing trustworthy to draw.
      if (readFor !== text || input.value.trim() !== text) return;
    }

    const good = lines.filter((line) => !line.error);
    const bad = lines.filter((line) => line.error);
    if (!good.length) return;

    input.value = bad.map((line) => line.raw).join("\n");
    lines = bad;
    readFor = input.value.trim();
    fit();
    markFilled();
    draw();

    const todos = getPanel("todo");
    const calToken = panel.stage({ add: ghostEvents(good) });
    const todoToken = todos?.stage?.({ add: ghostTodos(good) });
    try {
      const result = await api.postRaw("/api/calendar/add", {
        text: good.map((line) => line.raw).join("\n"),
        today: api.today(),
      });
      if (result.failed.length) giveBack(result.failed);
    } catch (error) {
      giveBack(good.map((line) => ({ ...line, error: error.message })));
    } finally {
      todos?.settle?.(todoToken);
      panel.settle(calToken);
    }
  };

  input.addEventListener("keydown", async (event) => {
    if (event.key === "Escape") {
      // Two presses, two things, and the second one has to be the way out.
      // Esc clears a box you have typed into — but on a box that is already
      // empty it is you asking to leave, so it falls through to the app
      // handler, which blurs and puts the ring back on the card.
      if (!input.value) return;
      event.stopPropagation();
      input.value = "";
      lines = [];
      readFor = "";
      fit();
      draw();
      return;
    }
    // Enter alone is a newline — the box holds a list. Ctrl/Cmd+Enter commits,
    // and so does a bare Enter while the box still holds a single line, which
    // is what the muscle memory from the old input expects.
    if (event.key !== "Enter") return;
    if (!event.ctrlKey && !event.metaKey && input.value.includes("\n")) return;
    event.preventDefault();
    await commit();
  });

  return {
    node: wrap,

    /** What the caret was doing before a re-render, or null if it was elsewhere. */
    focusState: () =>
      document.activeElement === input
        ? { start: input.selectionStart, end: input.selectionEnd }
        : null,

    restoreFocus: (state) => {
      if (!state) return;
      input.focus();
      input.setSelectionRange(state.start, state.end);
    },

    focus: () => input.focus(),
  };
}
