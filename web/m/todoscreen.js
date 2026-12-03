// The day: the todo list, and what today asks for.
//
// The app's other half, and the only part of it that is mostly for reading.
//
// The five logs answer "what have I already put down?"; these three answer
// "what is still owed?", from three directions that do not overlap:
//
//   todo    the list — overdue, due, and the ones with no day on them at all.
//           The one screen here you can write to, and both writes go through
//           the same queue everything else does.
//   owed    what *today* asks for. `dayTasks` off `day.state`, which is the
//           desktop's own list rather than a second opinion about it.
//   agenda  the calendar. Today's events, and tomorrow's once the day has
//           turned over and the laptop has not been reachable since.
//
// All three draw from one cached `DayPanel` and one request. See the block
// at `stillTrue` in `held.js` for what survives a rollover and what does not.
//
// Kept out of `app.js` the way `boxing.js` is. Everything is drawn with what
// `app.js` hands over in `ctx` -- `{ el, day, toast, sendDay, notRead,
// section, left }`, where `day` is the cached `DayPanel` as of that draw.

import { dayTasks, optional, required, score } from "../app/day.js";
import { hueMap } from "../app/dayplan.js";
import {
  clock as dueClock, dayLabel as dueLabel, groupByDay, keyFor, shorten, undatedItems,
} from "../app/todolist.js";
import { pending } from "./queue.js";
import { safeTap } from "./tap.js";
import { today } from "./when.js";

/** Ticks the queue is still carrying, as `{ [todo_id]: done }`. */
const queuedTicks = () =>
  Object.fromEntries(
    pending()
      .filter((e) => e.path === "/api/todo/done")
      .map((e) => [e.body.todo_id, e.body.done]),
  );

/** Lines typed into the box and not yet sent, as rows the list can draw.
 *
 *  Given negative ids so nothing can collide with a real `todo.id`, and so the
 *  tick handler can refuse them: an item the laptop has never heard of cannot
 *  be marked done, and offering the gesture would queue a write against an id
 *  that does not exist. */
const queuedAdds = () =>
  pending()
    .filter((e) => e.path === "/api/calendar/add")
    .map((e, i) => ({
      id: -(i + 1),
      title: String(e.body.text ?? "").replace(/^todo\s+/i, ""),
      subject: null,
      due_date: null,
      start: null,
      done: false,
      done_at: null,
      event_deleted: true,
      queued: true,
    }));

/**
 * The list as it will be once the queue has drained.
 *
 * The same promise the five logs make: what is on screen is what the day will
 * look like when the laptop next hears about it, so a tick greys its row at
 * once rather than at the next successful send. A tap that appears to have
 * missed gets tapped again, and on a list of things you are crossing off that
 * is how one reading gets ticked twice.
 */
export function todoRows({ day }) {
  const ticks = queuedTicks();
  const rows = (day?.todo?.items ?? []).map((item) =>
    item.id in ticks
      ? { ...item, done: ticks[item.id], done_at: ticks[item.id] ? new Date().toISOString() : null,
          queued: true }
      : item,
  );
  return [...queuedAdds(), ...rows];
}

/** Tick, or untick. Everything the row needs to know about writing. */
function tickTodo({ toast, sendDay }, item) {
  if (item.id < 0) {
    toast("that one has not reached the laptop yet — send it first");
    return;
  }
  sendDay("/api/todo/done", { todo_id: item.id, done: !item.done }, "tick");
  // Named rather than merely counted, because the whole risk on this screen is
  // ticking something you did not mean to and not noticing which. Saying it
  // back is most of the undo.
  toast(item.done
    ? `“${shorten(item.title, item.subject)}” put back`
    : `“${shorten(item.title, item.subject)}” ticked — it is under “done”`);
}

/**
 * One row of the list. A button, so the keyboard and a screen reader get it
 * for free, with the tap guard over the top.
 *
 * --- the subject, as colour -------------------------------------------------
 *
 * `hues` is the laptop's own subject colouring, off the same `hueMap` the week
 * grid gives its calendars — one scheme across both devices and both screens,
 * rather than three.
 *
 * It replaces a rail drawn in the tab's hue, which was orchid on every row
 * because orchid is what `todo` means in the bar. That was a defensible rule
 * and the wrong one here: every other screen in this app asks one question, so
 * painting the whole of it one colour says which question you are answering.
 * A todo list is the exception — it is six classes and a chore, and the thing
 * you need to see from the doorway is *which* of them the next four rows are.
 * A list where every row is the same colour is a list you have to read; a
 * list where 380 is blue and Homework is green is one you skim.
 *
 * The alias key beside the title takes the same hue, so the rail and the three
 * letters you actually typed say the same thing twice — which is what makes
 * the colour learnable rather than decorative.
 */
function todoRow(ctx, item, shortKey, hues) {
  const { el } = ctx;
  const hue = item.subject ? hues.get(item.subject) : null;
  return el("button.todo", {
    class: `${item.done ? "done" : ""}${item.queued ? " queued" : ""}`
      + `${hue == null ? "" : " has-subject"}`,
    style: hue == null ? null : `--hue:${hue}`,
    // The stored title, which is the one on the Google event, so what the row
    // is named after survives having its subject taken off the front.
    "aria-label": `${item.title} — ${item.done ? "mark as still to do" : "mark done"}`,
    ...safeTap(() => tickTodo(ctx, item)),
  },
    el("span.todo-box", { "aria-hidden": true, text: item.done ? "×" : "" }),
    el("span.todo-title", { text: shorten(item.title, item.subject) }),
    item.subject ? el("span.todo-key", { text: shortKey(item.subject) }) : null,
    item.start ? el("span.todo-at", { text: dueClock(item.start) }) : null,
    // Its Google event is still standing. Only ever shown after a delete that
    // *failed* — an undated item never had an event, so it can never say this,
    // and neither can a row ticked on this phone a moment ago: the laptop has
    // not been asked to take the event down yet, so "still on the calendar" is
    // true and means nothing. Saying it there would put a warning on every
    // tick made away from wifi, which is most of them.
    item.done && !item.event_deleted && !item.queued
      ? el("span.todo-stuck", { text: "on cal" })
      : null,
  );
}

/**
 * The box, and the one thing it writes.
 *
 * Every line is prefixed `todo `, which is the desktop box's own grammar for
 * "this is work, and it is not on a day". That is the whole feature: the phone
 * has no calendar picker, no preview and no date parsing on screen, and a line
 * typed here can therefore only ever produce the one kind of row that needs
 * none of them. Anything with a day in it is a thing you are better off adding
 * from the week grid, where you can see what it collides with.
 *
 * A `todo ` already typed at the front is dropped rather than doubled, because
 * knowing the desktop's grammar should not be punished.
 *
 * Note that `calparse` still *reads* a day out of the line and then discards
 * it, since `todo` forces undated — "laundry friday" is stored as "Laundry".
 * The placeholder says undated for that reason.
 */
function addBox({ el, sendDay }) {
  const field = el("input.amount", {
    type: "text",
    placeholder: "something to do",
    enterkeyhint: "done",
    autocapitalize: "sentences",
    autocomplete: "off",
  });
  const commit = () => {
    const text = field.value.trim().replace(/^todo\s+/i, "");
    if (!text) return;
    field.value = "";
    // Blurred first: the row it adds appears below the keyboard otherwise, and
    // on a list you are adding several things to that reads as nothing having
    // happened.
    field.blur();
    sendDay("/api/calendar/add", { text: `todo ${text}` }, "todo");
  };
  field.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); commit(); }
  });
  // `.addbox` is the gap under it and nothing else. The box is a control and
  // the heading below it is the top of the list — two different kinds of
  // thing, an 8px `.row` margin apart, which read as one block with a line
  // through it.
  return el("div.row.addbox", null, field, el("button.go.small", { text: "add", onclick: commit }));
}

/** The todo list. */
export function todoScreen(ctx) {
  const { el, day, notRead, section } = ctx;
  if (!day) return [notRead("the list")];
  const rows = todoRows(ctx);
  const shortKey = keyFor(day.todo.aliases ?? []);
  // Over every subject in the list rather than over the aliases in config, so
  // an item whose class has since been removed from `[todo.subjects]` still
  // gets a colour instead of falling to the default. Same rule the laptop's
  // panel follows, for the same reason.
  const hues = hueMap([...new Set(rows.map((i) => i.subject).filter(Boolean))]);
  const row = (item) => todoRow(ctx, item, shortKey, hues);
  // Today's date and not the panel's, so a list cached yesterday re-groups
  // against the day you are standing in: what was "today" becomes "overdue"
  // on its own, which is the honest reading and the one that keeps a late
  // reading visible.
  const groups = groupByDay(rows, today());
  const undated = undatedItems(rows);
  const finished = rows.filter((i) => i.done);

  return [
    addBox(ctx),
    ...groups.map((group) =>
      section(
        group.overdue ? `overdue · ${group.items.length}` : dueLabel(group.date, today()),
        group.items.map(row),
        group.overdue ? "late" : "",
      )),
    undated.length ? section(`no date · ${undated.length}`,
      undated.map(row)) : null,
    !groups.length && !undated.length
      ? el("p.empty", { text: "nothing owed — add a line above" })
      : null,
    // Collapsed, and it is the undo. A tick is one tap and this is where the
    // row it moved went, so "I did not mean that" is two taps rather than a
    // trip to the laptop.
    finished.length
      ? el("details.done-box", null,
          el("summary", { text: `${finished.length} done` }),
          ...finished.map(row))
      : null,
  ];
}

/** What today asks for: the required five and the optional rest. */
export function owedScreen({ el, day, notRead, section, left }) {
  if (!day) return [notRead("what today asks for")];
  // Dropped rather than shown stale — see `stillTrue` in `held.js`. Yesterday is
  // not a worse answer to this question, it is a wrong one.
  if (!left().owed) {
    return [el("p.empty.cold", {
      text: "this is yesterday's copy — what today asks for has not been read yet",
    })];
  }
  const list = dayTasks(day.state);
  const core = required(list);
  const rest = optional(list);
  const done = core.filter((t) => t.done).length;
  const { earned, available } = score(list);

  // A mark, not a box. The todo rows next door wear a box and it is a control
  // you tap; nothing on this screen is, and two things that look the same and
  // answer differently to a finger is the worst kind of small frustration. A
  // row here is a report about somewhere else in the app.
  const line = (task) =>
    el("div.owed", { class: task.done ? "done" : "" },
      el("span.owed-mark", { "aria-hidden": true, text: task.done ? "✦" : "·" }),
      el("span.todo-title", { text: task.label }),
      task.points ? el("span.todo-key", { text: `${task.points}` }) : null,
    );

  return [
    section(
      done === core.length ? `required · all ${core.length} ✦` : `required · ${done} of ${core.length}`,
      core.map(line),
      done === core.length ? "" : "late",
    ),
    rest.length
      ? section(`optional · +${earned} of ${available} pts`, rest.map(line))
      : null,
    // Read-only, and it says so once rather than beside every row. Four of
    // these are answered on this phone and the rest are answered at the
    // laptop; none of them is answered here.
    el("p.heard", { text: "read only — the logs tab is where the phone answers these" }),
  ];
}
