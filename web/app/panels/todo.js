// What is owed, and when.
//
// The list is filled from the calendar box above it — there is no second input
// here, on purpose. One grammar, one place to type, and this panel is the
// *answer* rather than a second way to ask. What arrives here is whatever the
// box sent to a calendar named in `[todo].todo_calendars`; everything else it
// writes is an ordinary event and never appears.
//
// Three things about the layout are decisions rather than defaults:
//
// Overdue work sits at the top and stays there. Nothing rolls forward and
// nothing is hidden after a week — a reading you skipped is still owed, and a
// list that quietly drops it is a list that helps you forget it.
//
// Days are the grouping, not subjects. Subjects are what you *typed*; days are
// what you have to act on, and the question this panel answers at 9am is "what
// is due today", never "how much Operating Systems is there in total".
//
// The subject is a *colour* rather than a chip, and that swap is most of what
// makes the list readable. A chip repeating "US National Security Policy
// Making" beside a title that begins "US National Security Policy Making:" is
// the same eleven words twice on one row, and it was pushing every line to
// three. Now the alias tag carries the subject in the three letters you
// actually typed, the rail down the left carries it as colour, and the title
// has its own subject stripped off the front — so the row reads "Quiz on the
// Civil War and Saving the Union", which is the part that identifies it.
//
// The hues come from `hueMap` in `dayplan.js` — the same function the week grid
// colours its calendars with, and now the same one the phone's todo list uses.
// Same twelve-hue palette, same rule that gold is reserved for "done" — a subject
// and a calendar are different things, but they are both "one of a small set of
// named categories that has to be told apart on a 3px border", and two
// colouring schemes on one screen is one more than anybody can hold.
//
// Undated work is a second list under a rule. It is the same rows with no day
// on them — "fix the coffee table" — and it is kept below rather than mixed in
// because a list sorted by date cannot hold something that has no date without
// inventing a position for it. See `todo.py`: these are the rows that exist
// only here, with no Google event behind them.
//
// A click opens a small menu at the pointer rather than ticking outright: mark
// complete, change day, open the event. "Change day" swaps the same menu for a
// day picker — the next week by name, a week later, or any date.
//
// Every write is drawn before it is sent — see `stage` below. A tick strikes
// the row through and takes its block off the week grid at once; a move puts
// the row under its new day and the block on it; and a line typed into the
// calendar box appears here, dimmed, while gcalcli is still writing it. Each
// is undone, with a toast, if the server refuses it.
//
// Ticking is local-first on the server too: the tick commits, and the Google
// event is deleted behind it. When that delete fails the item stays done and says
// its event is still standing, because an unreachable Google is not a reason
// to refuse to mark homework done. A move is the other way round — see
// `todo_move` in routes/agenda.py: the new event is written first, so a failure can
// only leave the work on the calendar twice, never nowhere.

import * as api from "../api.js";
import { el, link, mount } from "../dom.js";
import { get as getPanel } from "../panel.js";
import { hueMap } from "../dayplan.js";
import { openMenu } from "../popmenu.js";
import { toast } from "../ui.js";

/** `iso` plus `n` days, in local time — the same calendar `api.today` reads. */
const shift = (iso, n) => {
  const [y, m, d] = iso.split("-").map(Number);
  return api.localISO(new Date(y, m - 1, d + n));
};

// Just the date: the label beside it already says the weekday, or "tomorrow".
const MONTH = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];
const stamp = (iso) => {
  const [, m, d] = iso.split("-").map(Number);
  return `${MONTH[m - 1]} ${d}`;
};
// The grouping and the two shortenings live in `../todolist.js` now, and are
// re-exported here because they were this file's public surface before the
// phone had a todo screen of its own. Where a row goes is as much the
// definition of the list as the rows are, and two clients that group
// differently produce two different backlogs off one table.
export { groupByDay, shorten, undatedItems } from "../todolist.js";
import { clock, dayLabel, groupByDay, keyFor, shorten, undatedItems } from "../todolist.js";

export default {
  id: "todo",
  title: "✦ what is owed",
  tab: "home",
  // Beside the year rather than under it. Both are worth about half the width
  // and neither fills it, so stacking them left a full-width card with an empty
  // half beside it and pushed this one under the fold. See `.hero` in the
  // stylesheet, which grew six columns for exactly this.
  slot: "hero",
  hero: true,
  span: 3,

  // The last list the server sent. Held so a redraw — of a write, or of the
  // next render while its fetch is out — costs a paint rather than a request.
  data: null,

  // Writes asked for and not yet confirmed, drawn over `data`. `patch` is
  // fields to overwrite on an existing row, by id; `add` is rows that do not
  // exist yet (a line the calendar box is still writing).
  staged: new Map(),
  stageSeq: 0,

  // Which fetch's answer is on screen. A list is accepted only if it was
  // *asked for* after the one showing — so a slow fetch that left before a
  // write cannot land after it and quietly take the write back off screen.
  asked: 0,
  shown: 0,

  async fetch() {
    const ticket = ++this.asked;
    const panel = await api.get("/api/todo", { date: api.today() });
    if (ticket > this.shown) {
      this.shown = ticket;
      this.data = panel;
    }
  },

  stage({ add = [], patch = {} } = {}) {
    const token = ++this.stageSeq;
    this.staged.set(token, { add, patch });
    this.redraw();
    return token;
  },

  unstage(token) {
    if (token != null && this.staged.delete(token)) this.redraw();
  },

  /**
   * A write that landed: read the list again, then drop the guess, in one
   * paint. If the read fails the write still happened, so its patch is folded
   * into the list in hand rather than thrown away.
   */
  async settle(token) {
    if (token == null) return;
    try {
      await this.fetch();
    } catch {
      const op = this.staged.get(token);
      if (op && this.data) {
        this.data = {
          ...this.data,
          items: this.data.items.map((i) =>
            op.patch[i.id] ? { ...i, ...op.patch[i.id], pending: false } : i),
        };
      }
    }
    this.staged.delete(token);
    this.redraw();
  },

  redraw() {
    if (this.data && this.node?.isConnected) this.draw(this.node);
  },

  /** The list as it will be once everything staged has landed. */
  view() {
    const ops = [...this.staged.values()];
    const items = this.data.items.map((item) => {
      const patches = ops.map((op) => op.patch[item.id]).filter(Boolean);
      return patches.length ? Object.assign({ ...item }, ...patches) : item;
    });
    // A row being written that the list already holds has landed; drawing the
    // guess as well would show it twice until its own `settle`.
    for (const ghost of ops.flatMap((op) => op.add)) {
      const there = items.some((i) =>
        !i.done && i.title === ghost.title && i.due_date === ghost.due_date);
      if (!there) items.push({ ...ghost, pending: true });
    }
    return items;
  },

  async render(node) {
    // What is in hand first, so a rerender from elsewhere (the calendar box,
    // the live timer) never shows the old list while the new one is fetched.
    if (this.data) this.draw(node);
    await this.fetch();
    this.draw(node);
  },

  draw(node) {
    const panel = { ...this.data, items: this.view() };
    const todayISO = api.today();
    const groups = groupByDay(panel.items, todayISO);
    const undated = undatedItems(panel.items);
    const finished = panel.items.filter((i) => i.done);

    // One hue per subject, assigned by the same function the week grid colours
    // its calendars with. Over every subject in the payload rather than over
    // the aliases in config, so an item whose class has since been removed from
    // `[todo.subjects]` still gets a colour instead of falling to the default.
    const subjects = [...new Set(panel.items.map((i) => i.subject).filter(Boolean))];
    const hues = hueMap(subjects);
    const shortKey = keyFor(panel.aliases);

    // The week grid draws these same items as events, so every write here is
    // staged there too. Matched by date + title + calendar, which is how the
    // server finds the event to delete.
    const cal = getPanel("cal");
    const asEvent = (item, date = item.due_date) => ({
      date,
      start: item.start ? item.start.slice(0, 5) : null,
      end: item.end ? item.end.slice(0, 5) : null,
      title: item.title,
      // An undated item has never been filed; `todo_move` files it where a
      // dated line about its subject would have gone.
      calendar: item.calendar
        ?? (item.subject ? panel.default_calendar : panel.event_calendar),
    });

    /**
     * Draw it, send it, then confirm it or take it back.
     *
     * `calOp` is what the grid should show meanwhile, or null when the write
     * does not touch Google (un-ticking leaves a deleted event deleted). The
     * week grid used to be told to forget and refetch *after* the reply —
     * `settle` still does that, it just no longer stands between the click
     * and the screen.
     */
    const write = (patch, calOp, request, landed = () => {}) => {
      const token = this.stage({ patch: { [patch.id]: { ...patch, pending: true } } });
      const calToken = calOp ? cal?.stage?.(calOp) : null;
      return request()
        .then((reply) => {
          landed(reply);
          this.settle(token);
          cal?.settle?.(calToken);
        })
        .catch((e) => {
          this.unstage(token);
          cal?.unstage?.(calToken);
          throw e;
        });
    };

    const tick = (item, done) => write(
      { id: item.id, done },
      done && item.due_date && !item.event_deleted ? { hide: [asEvent(item)] } : null,
      () => api.postRaw("/api/todo/done", { todo_id: item.id, done, today: todayISO }),
    );

    const move = (item, date) => {
      toast(`moved to ${dayLabel(date, todayISO)}`, "info");
      return write(
        { id: item.id, due_date: date },
        {
          hide: item.due_date && !item.event_deleted ? [asEvent(item)] : [],
          add: [asEvent(item, date)],
        },
        () => api.postRaw("/api/todo/move", { todo_id: item.id, date, today: todayISO }),
        (reply) => { if (reply?.warning) toast(reply.warning); },
      );
    };

    // A pick closes the menu first, so a slow gcalcli is never a menu stuck
    // open over the list — and a failure lands as a toast, not a dead click.
    const run = (close, work) => {
      close();
      work().catch((e) => toast(e.message));
    };

    const dayMenu = (item) => {
      const from = item.due_date ?? todayISO;
      const days = [0, 1, 2, 3, 4, 5, 6].map((n) => shift(todayISO, n));
      const weekOn = shift(from, 7);
      const pickDate = el("input.popmenu-date", {
        type: "date",
        value: item.due_date ?? "",
        "aria-label": "any date",
      });
      const go = el("button.popmenu-go", { type: "button", text: "move" });
      const any = el("div.popmenu-any", null, pickDate, go);
      const entries = [
        { heading: item.due_date ? `move from ${dayLabel(item.due_date, todayISO)} to…` : "put it on…" },
        ...days.map((iso) => ({
          label: dayLabel(iso, todayISO),
          hint: stamp(iso),
          current: iso === item.due_date,
          pick: ({ close }) => run(close, () => move(item, iso)),
        })),
        ...(days.includes(weekOn) ? [] : [{
          label: "a week later",
          hint: stamp(weekOn),
          pick: ({ close }) => run(close, () => move(item, weekOn)),
        }]),
        any,
      ];
      return { entries, pickDate, go };
    };

    const menuFor = (event, item, anchor) => {
      const entries = [];
      if (item.done) {
        entries.push({ label: "mark still to do", pick: ({ close }) => run(close, () => tick(item, false)) });
      } else {
        entries.push(
          { label: "mark complete", hint: "✓", pick: ({ close }) => run(close, () => tick(item, true)) },
          {
            label: item.due_date ? "change day…" : "give it a day…",
            pick: ({ close, show }) => {
              const { entries: days, pickDate, go } = dayMenu(item);
              const submit = () => {
                if (!pickDate.value || pickDate.value === item.due_date) return;
                run(close, () => move(item, pickDate.value));
              };
              go.onclick = (e) => { e.stopPropagation(); submit(); };
              pickDate.onkeydown = (e) => { if (e.key === "Enter") submit(); };
              show(days);
            },
          },
        );
      }
      // The event itself, for anything there is more to than a day — the
      // description, the time, who else is on it.
      // `link` is the http(s)-only gate every other outbound URL goes through.
      const out = item.event_url && !item.event_deleted ? link(item.event_url, "") : null;
      if (out instanceof HTMLAnchorElement) {
        entries.push({
          label: "open in calendar",
          hint: "↗",
          pick: ({ close }) => {
            close();
            window.open(out.href, "_blank", "noopener,noreferrer");
          },
        });
      }
      openMenu(event, anchor, entries);
    };

    // A row is a button, not a checkbox in a label.
    //
    // The box itself was the largest thing on the row — a 13px control holding
    // the full line-height open, repeated down a list whose actual content is
    // three words and a time. So the row *is* the control, and a `⋯` appears
    // in the right margin under the cursor, where it costs no layout at rest.
    // A `<button>` rather than a clickable div because that is what
    // `nav.ITEMS` walks, so `i` still steps the list and Enter opens the menu.
    // Right-click opens the same one, since that is where the shape came from.
    const row = (item) =>
      el("button.todo-row", {
        class: [item.done && "done", item.subject && "has-subject", item.pending && "pending"]
          .filter(Boolean).join(" "),
        // The full stored title, which is the one on the Google event — so the
        // thing the row is named after is always one hover away even though the
        // line on screen has had its subject taken off the front.
        title: item.title,
        "aria-haspopup": "menu",
        style: item.subject ? `--hue:${hues.get(item.subject)}` : null,
        // A row the calendar box is still writing has no id to act on yet;
        // its menu works once the server has answered, a moment later.
        onclick: (e) => { if (item.id != null) menuFor(e, item, e.currentTarget); },
        oncontextmenu: (e) => {
          e.preventDefault();
          if (item.id != null) menuFor(e, item, e.currentTarget);
        },
      },
        el("span.todo-title", { text: shorten(item.title, item.subject) }),
        item.subject ? el("span.todo-key", { text: shortKey(item.subject) }) : null,
        item.start ? el("span.todo-at", { text: clock(item.start) }) : null,
        // Only ever shown when it is true, and it is true only after a delete
        // that failed. Silence is the normal state — and an undated item never
        // had an event, so it can never say this.
        item.done && !item.event_deleted && !item.pending
          ? el("span.todo-stuck", { title: "still on the calendar — gcalcli could not remove it",
              text: "on calendar" })
          : null,
      );

    mount(node,
      groups.length
        ? el("div.todo-list", null,
            ...groups.map((group) =>
              el("div.todo-day", { class: group.overdue ? "overdue" : "" },
                el("div.todo-when", {
                  text: group.overdue ? `overdue · ${group.items.length}`
                                      : dayLabel(group.date, todayISO),
                }),
                ...group.items.map(row),
              ),
            ),
          )
        : el("div.faint", { text: "nothing due — add a line to the week above" }),

      // The rule is drawn whenever there is anything under it. Absent on an
      // account with no undated work, rather than a heading over an empty
      // list saying a feature exists — the box's own refusal message is where
      // that is advertised, at the moment it is useful.
      undated.length
        ? el("div.todo-undated", null,
            el("div.todo-when", { text: `no date · ${undated.length}` }),
            ...undated.map(row),
          )
        : null,

      finished.length
        ? el("details.todo-done-box", null,
            el("summary.faint", { text: `${finished.length} done recently` }),
            ...finished.map(row),
          )
        : null,
    );
  },
};
