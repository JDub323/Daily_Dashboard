// The post-practice page: the notebook half of the session tab.
//
// Asked for 2026-11-27. Practice opens with a HIIT block he wears the watch
// for; the rest is technique work, not logged as load. So the page asks:
//
//   - which HIIT it was (full, upper, lower, core, cardio) and its RPE. The
//     minutes, start and heart rate are the watch's `hiit` activity, which
//     the laptop pushes about as soon as its sync sees it. With no activity
//     the minutes are typed;
//   - what he learned, and what needs work;
//   - whether he sparred -- a yes offers the spar card next, logged as its own
//     session as it always was.
//
// Then the next step: today's card on the round clock (`rounds.toml`'s
// `[week]`), and after the clock the ordinary session log.
//
// One page per day on the laptop (`dashboard/practice.py`); saving again
// replaces it. Kept out of `app.js` for the reason `boxing.js` is. `ctx` is
// `{ el, optsClass, draw, toast, send, today, panel, queued, rpeAnchor,
// watchLine, heartWords, clockTime, todaysCard, onSpar, onCard }`.

const HIITS = ["full", "upper", "lower", "core", "cardio"];

const DRAFT_KEY = "dashboard.m.practice";

/** The page being filled in, kept across the app being killed -- a sentence
 *  half-written in the locker room is worth keeping. Dated, so yesterday's
 *  draft is not offered tomorrow. */
const blank = (date) => ({
  date, activity: null, hiit: null, rpe: null, minutes: "", learned: "", work_on: "", sparred: null,
});

let draft = (() => {
  try {
    const held = JSON.parse(localStorage.getItem(DRAFT_KEY) ?? "null");
    return held && typeof held === "object" && held.date ? held : null;
  } catch {
    return null;
  }
})();

const save = () => {
  try { localStorage.setItem(DRAFT_KEY, JSON.stringify(draft)); } catch { /* memory only */ }
};

/** Whether the page is being edited, rather than showing what was saved. */
let editing = false;

function current(ctx) {
  const day = ctx.today();
  if (!draft || draft.date !== day) draft = blank(day);
  return draft;
}

/** Open the page on one of the watch's HIITs -- the push, or the button on
 *  the "recorded, not logged" row. */
export function pickActivity(ctx, id) {
  const d = current(ctx);
  d.activity = id;
  editing = true;
  save();
}

/** The page saved today: the laptop's, or the body still in the queue. */
function savedToday(ctx) {
  const day = ctx.today();
  const queued = ctx.queued("/api/practice").filter((b) => b.date === day).at(-1);
  if (queued) return { ...queued, queued: true };
  const note = ctx.panel()?.practice_today;
  return note && note.date === day ? note : null;
}

const hiitActivities = (ctx) => (ctx.panel()?.activities_today ?? []).filter((a) => a.ask === "practice");

/** The session the saved page logged, from today's list. */
const sessionOf = (ctx, note) =>
  note?.session_id ? (ctx.panel()?.sessions_today ?? []).find((s) => s.id === note.session_id) : null;

export function practiceScreen(ctx) {
  const saved = savedToday(ctx);
  if (saved && !editing) return summary(ctx, saved);
  return form(ctx);
}

function form(ctx) {
  const { el, optsClass } = ctx;
  const d = current(ctx);
  const hiits = hiitActivities(ctx);
  // The watch's HIIT: the one picked, or the day's only one, or the latest.
  const watch = hiits.find((a) => a.id === d.activity) ?? hiits.at(-1) ?? null;

  const set = (patch, redraw = true) => {
    Object.assign(d, patch);
    save();
    if (redraw) ctx.draw();
  };

  const text = (field, placeholder) => {
    const box = el("textarea.amount.words-box", {
      value: d[field], placeholder, "aria-label": placeholder, autocapitalize: "sentences",
      maxlength: 500,
    });
    box.value = d[field];
    // No redraw while typing: it would rebuild the box under the keyboard.
    box.addEventListener("input", () => set({ [field]: box.value }, false));
    return box;
  };

  const minutes = el("input.amount", {
    type: "text", inputmode: "numeric", value: d.minutes, placeholder: "minutes",
    "aria-label": "HIIT minutes",
  });
  minutes.addEventListener("input", () => {
    set({ minutes: minutes.value }, false);
    minutes.classList.remove("bad");
  });

  const commit = () => {
    const body = {
      date: ctx.today(),
      learned: d.learned.trim().slice(0, 500),
      work_on: d.work_on.trim().slice(0, 500),
      sparred: d.sparred === true,
    };
    if (d.hiit || d.rpe) {
      if (!d.hiit || !d.rpe) return void ctx.toast("pick which HIIT and an RPE");
      body.hiit = d.hiit;
      body.rpe = d.rpe;
      if (watch) {
        body.activity_id = watch.id;
      } else if (!sessionOf(ctx, ctx.panel()?.practice_today)) {
        const mins = Number(String(d.minutes).trim());
        if (!Number.isInteger(mins) || mins < 1 || mins > 600) {
          minutes.classList.add("bad");
          return void ctx.toast("no HIIT from the watch — how many minutes?");
        }
        body.minutes = mins;
      }
    } else if (!body.learned && !body.work_on && !body.sparred) {
      return void ctx.toast("nothing to save yet");
    }
    if (ctx.send("/api/practice", body, "post-practice")) {
      draft = blank(ctx.today());
      editing = false;
      save();
      ctx.draw();
    }
  };

  return [
    el("div.q", null,
      el("div.q-head", null,
        el("span.q-name", { text: "HIIT" }),
        el("span.q-hint", {
          text: watch
            ? [ctx.clockTime(watch.started), `${watch.minutes}m`, ctx.heartWords(watch, null)]
              .filter(Boolean).join(" · ")
            : "nothing from the watch yet",
        }),
      ),
      watch && ctx.watchLine(watch) ? el("p.rec-note", { text: ctx.watchLine(watch) }) : null,
      // Two HIITs on one day (a start pressed twice): say which.
      hiits.length > 1
        ? el(optsClass(hiits.map((a) => ctx.clockTime(a.started))), null, ...hiits.map((a) =>
            el("button.opt", {
              class: watch === a ? "on" : "",
              "aria-pressed": watch === a,
              text: `${ctx.clockTime(a.started)} · ${a.minutes}m`,
              onclick: () => set({ activity: a.id }),
            })))
        : null,
      el(optsClass(HIITS), null, ...HIITS.map((h) =>
        el("button.opt", {
          class: d.hiit === h ? "on" : "",
          "aria-pressed": d.hiit === h,
          text: h,
          onclick: () => set({ hiit: d.hiit === h ? null : h }),
        }))),
      el("div.q-group", { text: d.rpe ? `rpe · ${ctx.rpeAnchor[d.rpe]}` : "rpe" }),
      el("div.opts.opts-5", null, ...Array.from({ length: 10 }, (_, i) => i + 1).map((n) =>
        el("button.opt.num", {
          class: d.rpe === n ? "on" : "",
          "aria-pressed": d.rpe === n,
          text: String(n),
          onclick: () => set({ rpe: d.rpe === n ? null : n }),
        }))),
      watch || sessionOf(ctx, ctx.panel()?.practice_today) ? null : el("div.row", null, minutes),
    ),
    el("div.q", null,
      el("div.q-head", null, el("span.q-name", { text: "learned" })),
      text("learned", "what clicked today"),
    ),
    el("div.q", null,
      el("div.q-head", null, el("span.q-name", { text: "work on" })),
      text("work_on", "what needs work"),
    ),
    el("div.q", null,
      el("div.q-head", null, el("span.q-name", { text: "sparred?" })),
      el("div.opts.opts-2", null, ...[[false, "no"], [true, "yes"]].map(([value, label]) =>
        el("button.opt", {
          class: d.sparred === value ? "on" : "",
          "aria-pressed": d.sparred === value,
          text: label,
          onclick: () => set({ sparred: d.sparred === value ? null : value }),
        }))),
    ),
    el("button.go.commit", { text: "save", onclick: commit }),
  ];
}

/** What was saved, and where to go next. */
function summary(ctx, note) {
  const { el } = ctx;
  const session = sessionOf(ctx, note);
  const hiit = note.queued
    ? (note.hiit ? `${note.hiit} · rpe ${note.rpe}` : null)
    : session
      ? `${(session.focus ?? "").split(".").at(-1) || "HIIT"} · rpe ${session.rpe} · ${session.minutes}m`
      : null;
  const t = ctx.todaysCard();
  const next = t?.card ? `today's card: ${t.card.name} →` : t?.choose ? "choose a card →" : "round clock →";
  return [
    el("div.q.practice-saved", null,
      el("div.q-head", null,
        el("span.q-name", { text: "post-practice" }),
        el("span.q-hint", { text: note.queued ? "queued" : "saved" }),
      ),
      hiit ? el("p.rec-what", { text: `HIIT · ${hiit}` }) : null,
      note.learned ? el("p.practice-line", { text: `learned · ${note.learned}` }) : null,
      note.work_on ? el("p.practice-line", { text: `work on · ${note.work_on}` }) : null,
      note.sparred ? el("p.practice-line", { text: "sparred" }) : null,
    ),
    note.sparred ? el("button.go.commit", { text: "log the spar →", onclick: () => ctx.onSpar() }) : null,
    el("button.go.commit", { text: next, onclick: () => ctx.onCard() }),
    el("button.go.small", {
      text: "edit",
      onclick: () => {
        // The saved page back into the form, so editing is changing it rather
        // than starting over. The session's own answers where it has one.
        draft = {
          ...blank(ctx.today()),
          learned: note.learned ?? "",
          work_on: note.work_on ?? "",
          sparred: Boolean(note.sparred),
          hiit: note.hiit ?? (session?.focus?.startsWith("cardio.hiit.") ? session.focus.split(".").at(-1) : null),
          rpe: note.rpe ?? session?.rpe ?? null,
          activity: note.activity_id ?? session?.garmin_activity_id ?? null,
        };
        editing = true;
        save();
        ctx.draw();
      },
    }),
  ];
}
