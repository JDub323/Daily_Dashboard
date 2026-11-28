// The session tab's boxing rows: the round clock's setup, the week's rounds,
// the round cards, the rounds a session carries, and the spar card.
//
// Kept out of `app.js`, which several pieces of work edit at once, so that the
// hook there is small: the tab gets a `log | clock` switch, the session form
// gets `logExtras` above its RPE row, and its commit asks `collect` for the
// `rounds` and `spars` to post. Everything is drawn with the `el` and
// `optsClass` `app.js` hands over in `ctx`, so it wears the app's own controls
// rather than a second set; nothing here imports from `web/app`.
//
// `ctx` is `{ el, optsClass, draw, drawWhenFree, toast, boxing, queued, today,
// send }`: `boxing` the laptop's last `BoxingPanel` (or the cached one),
// `queued()` the session bodies still in the queue, `send` the app's own.

import {
  blankSpar, CARRIES, clearRounds, clockSpan, draftDays, dropRound, filmOk, HEAD, mmss, MODES,
  modeLabel, modeShort, planOf, roundEntry, roundsOn, sparEntry, sparFromClock, sparTouched,
  summary, timing, typedEntries, week,
} from "./rounds.js";
import { openRing, resumeRing } from "./ring.js";

// --- what is held between draws ------------------------------------------------

/** `practice`, `log` or `clock`, or null for "whichever is useful": the log
 *  once rounds are waiting for a session, the clock before. Memory only.
 *  `practice` is the post-practice page (`practice.js`), and is only ever
 *  chosen -- by the switch, a push, or a "post-practice" button. */
let side = null;

/** The clock's setup, remembered across opens so the pit is open → start. */
const SETUP_KEY = "dashboard.m.ringsetup";
const blankSetup = () => ({
  mode: null, card: null, timing: null, custom: { rounds: 3, round_s: null, rest_s: null },
  // What a fix-it card is fixing, typed before the clock starts. Kept with the
  // setup so a killed app still has it when the session is logged.
  fix: "",
});
let setup = (() => {
  try {
    const held = JSON.parse(localStorage.getItem(SETUP_KEY) ?? "null");
    return held && typeof held === "object" ? { ...blankSetup(), ...held } : blankSetup();
  } catch {
    return blankSetup();
  }
})();
const saveSetup = () => {
  try { localStorage.setItem(SETUP_KEY, JSON.stringify(setup)); } catch { /* memory only */ }
};

/** Whether the picked card is open to read in full — for a coach, or a holder. */
let reading = false;

/** The day the session form is answering for: today, or yesterday when its
 *  rounds were never logged and you asked to log them now. */
let forDay = null;

/** Clock rounds you have said are not this session's. Memory only. */
let heldBack = new Set();

/** Rounds typed in by hand: `[{ mode, count, round_s }]`. */
let typed = [];

/** The spar cards on the form, one per partner. */
let spars = [blankSpar()];

/** Which spar card's missing fields to mark, after a refused `log`. */
let sparBad = new Map();

/** Film boxes being typed into on the list, by spar id. */
const filmTyping = new Map();

const today = (ctx) => ctx.today();

/** The rounds in the draft for `day`, unless held back. */
const clocked = (day) => (heldBack.has(day) ? [] : roundsOn(day));

export const formDay = (ctx) => forDay ?? today(ctx);

/** The date a session logged now should carry, when it is not the one its
 *  start time implies -- yesterday's rounds, logged this morning. */
export const dateOverride = (ctx) => (forDay && forDay !== today(ctx) ? forDay : null);

// --- the switch ------------------------------------------------------------------

export function sideOf(ctx) {
  if (side) return side;
  return roundsOn(today(ctx)).length ? "log" : "clock";
}

/** Turn to a side from outside the switch: a push, or the post-practice
 *  page's next step. */
export function setSide(ctx, id) {
  side = id;
  ctx.draw();
}

/** In the order of an evening: practice, then the bag work on the clock, then
 *  its log. */
const SIDES = [["practice", "post-practice"], ["clock", "round clock"], ["log", "log"]];

export function sideSwitch(ctx) {
  const { el } = ctx;
  const now = sideOf(ctx);
  return el("div.intake.box-switch", { role: "group", "aria-label": "post-practice, clock or log" },
    ...SIDES.map(([id, label]) =>
      el("button.intake-cap", {
        "data-side": id,
        class: now === id ? "on" : "",
        "aria-pressed": now === id,
        text: label,
        onclick: () => {
          if (now === id) return;
          side = id;
          ctx.draw();
        },
      })),
  );
}

// --- the week ----------------------------------------------------------------------

const WEEKDAYS = ["S", "M", "T", "W", "T", "F", "S"];

function weekOf(ctx) {
  return week(ctx.boxing, ctx.queued(), [...roundsOn(today(ctx)), ...draftDays(today(ctx))
    .filter((d) => d !== today(ctx)).flatMap((d) => roundsOn(d))], today(ctx));
}

/**
 * This week's rounds by mode, and the spars against the club's rule.
 *
 * Boxing's version of sets per muscle group. A mode shows once it has a round
 * this week or a baseline from before the pit opened (`usual`, out of
 * `[training.rounds_now]`): 4 shadow, 0 bag, 6 mitts a week. The baseline is
 * printed as what it was, not as a target -- nobody has set one.
 */
export function weekLine(ctx) {
  const { el } = ctx;
  const w = weekOf(ctx);
  const usual = ctx.boxing?.usual ?? {};
  const shown = MODES.filter((m) => m.value !== "spar" && (w.counts[m.value] > 0 || m.value in usual));
  const cells = shown.map((m) =>
    el("div.wk-cell", { class: w.counts[m.value] ? "has" : "" },
      el("span.wk-n", { text: String(w.counts[m.value]) }),
      el("span.wk-k", { text: modeShort(m.value) }),
      m.value in usual ? el("span.wk-was", { text: `was ${usual[m.value]}` }) : null,
    ));

  // The spar days as a strip of the week, so "never two days running" is a
  // thing you can see rather than a sentence you have to check.
  const start = w.start;
  const [y, mo, d] = start.split("-").map(Number);
  const days = Array.from({ length: 7 }, (_, i) => {
    const date = new Date(y, mo - 1, d + i);
    const iso = `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
    return { iso, label: WEEKDAYS[i] };
  });
  const sparred = new Set(w.spars);
  const running = new Set(w.running.flatMap((day) => {
    const i = days.findIndex((x) => x.iso === day);
    return i > 0 ? [day, days[i - 1].iso] : [day];
  }));
  const verdict = w.over ? `${w.spars.length} — over ${w.sparMax}`
    : w.running.length ? "two days running"
      : w.sparredToday ? "not tomorrow"
        : w.spars.length >= w.sparMax ? "that is the week's"
          : "";
  return el("div.q.wk", null,
    el("div.q-head", null,
      el("span.q-name", { text: "this week" }),
      el("span.q-hint", { text: `${w.punching} punching rounds` }),
    ),
    cells.length ? el("div.wk-cells", null, ...cells) : el("p.empty", { text: "no rounds yet this week" }),
    el("div.wk-spar", { class: w.over || w.running.length ? "bad" : "" },
      el("span.wk-spar-n", { text: `spars ${w.spars.length} / ${w.sparMax}` }),
      el("span.wk-days", null, ...days.map((day) =>
        el("i", {
          class: [sparred.has(day.iso) && "on", running.has(day.iso) && "bad",
            day.iso === today(ctx) && "today"].filter(Boolean).join(" "),
          text: day.label,
          title: day.iso,
        }))),
      verdict ? el("span.wk-verdict", { text: verdict }) : null,
    ),
  );
}

// --- the clock's setup ------------------------------------------------------------

const cardsFor = (ctx, mode) => (ctx.boxing?.cards ?? []).filter((c) => c.mode === mode);
const cardOf = (ctx) => (ctx.boxing?.cards ?? []).find((c) => c.id === setup.card) ?? null;
const cardById = (ctx, id) => (ctx.boxing?.cards ?? []).find((c) => c.id === id) ?? null;

// --- today's card ------------------------------------------------------------------
//
// `rounds.toml`'s `[week]` names the card that follows practice each weekday,
// or `choose` for a pick-any day. A blank day is absent, and the clock is then
// set up by hand as it always was.

const WEEK_KEYS = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"];

/** `{ card }`, `{ choose: true }`, or null. */
export function todaysCard(ctx) {
  const iso = today(ctx);
  const key = WEEK_KEYS[new Date(`${iso}T12:00:00`).getDay()];
  const value = ctx.boxing?.week?.[key];
  if (!value) return null;
  if (value === "choose") return { choose: true };
  const card = cardById(ctx, value);
  return card ? { card } : null;
}

/** The clock, set up on today's card -- the post-practice page's next step. */
export function openToday(ctx) {
  const t = todaysCard(ctx);
  if (t?.card) setup = { ...setup, mode: t.card.mode, card: t.card.id, timing: null };
  saveSetup();
  side = "clock";
  ctx.draw();
}

/** The `today` row at the top of the clock: the day's card as one button, or
 *  every card on a choose-your-own day. Then, under a fix-it card, the box
 *  for what is being fixed. */
function todayRows(ctx) {
  const { el, optsClass } = ctx;
  const t = todaysCard(ctx);
  const out = [];
  const choices = t?.card ? [t.card] : t?.choose ? (ctx.boxing?.cards ?? []) : [];
  if (choices.length) {
    out.push(el("div.q", null,
      el("div.q-head", null,
        el("span.q-name", { text: "today" }),
        el("span.q-hint", { text: t.choose ? "choose your own" : "after practice" }),
      ),
      el(optsClass(choices.map((c) => c.name)), null, ...choices.map((c) =>
        el("button.opt", {
          class: setup.card === c.id ? "on" : "",
          "aria-pressed": setup.card === c.id,
          text: c.name,
          onclick: () => pick(ctx, { mode: c.mode, card: c.id, timing: null }),
        }))),
    ));
  }
  if (cardOf(ctx)?.fix) {
    const box = el("input.amount", {
      type: "text", value: setup.fix ?? "", placeholder: "what are you fixing?",
      "aria-label": "what are you fixing", autocapitalize: "sentences", autocomplete: "off",
      enterkeyhint: "done", maxlength: 120,
    });
    // Held without a redraw, which would close the keyboard mid-word.
    box.addEventListener("input", () => {
      setup = { ...setup, fix: box.value };
      saveSetup();
      box.classList.remove("bad");
    });
    out.push(el("div.q.fix-it", null,
      el("div.q-head", null,
        el("span.q-name", { text: "fixing" }),
        el("span.q-hint", { text: "saved with the session" }),
      ),
      el("div.row", null, box),
    ));
  }
  return out;
}

const LENGTHS = [60, 75, 90, 120, 150, 180];
const RESTS = [0, 30, 45, 60, 90];

/** The timing the clock would run, or null when it is not yet decided. */
function timingOf(ctx) {
  const card = cardOf(ctx);
  if (setup.timing === "custom") {
    const c = setup.custom;
    return c.rounds && c.round_s && c.rest_s != null ? c : null;
  }
  const preset = (ctx.boxing?.presets ?? []).find((p) => p.id === setup.timing);
  if (preset) return preset;
  if (card) return { rounds: card.rounds, round_s: card.round_s, rest_s: card.rest_s };
  return null;
}

function pick(ctx, patch) {
  setup = { ...setup, ...patch };
  saveSetup();
  ctx.draw();
}

function cardView(ctx, card) {
  const { el } = ctx;
  return el("div.card-read", null,
    el("div.card-title", null,
      el("span.card-name", { text: card.name }),
      el("span.card-meta", { text: `${modeLabel(card.mode)} · ${timing(card.rounds, card.round_s)} · rest ${mmss(card.rest_s)}` }),
    ),
    card.draft ? el("p.card-draft", { text: "draft — for a coach to change" }) : null,
    card.aim ? el("p.card-aim", { text: card.aim }) : null,
    card.holder ? el("p.card-holder", { text: `holder: ${card.holder}` }) : null,
    card.before ? el("p.card-line", { text: `before · ${card.before}` }) : null,
    card.every ? el("p.card-line", { text: `every round · ${card.every}` }) : null,
    card.split?.length
      ? el("p.card-line", {
          text: `each round · ${card.split.map((s, i) => `${s} s ${card.split_names?.[i] ?? ""}`.trim()).join(", then ")}, repeated`,
        })
      : null,
    card.round?.length
      ? el("ol.card-rounds", null, ...card.round.map((r) =>
          el("li", null,
            el("span.card-do", { text: r.do }),
            r.holder ? el("span.card-hold", { text: `holder: ${r.holder}` }) : null,
          )))
      : null,
    card.between ? el("p.card-line", { text: `in the rest · ${card.between}` }) : null,
    card.after ? el("p.card-line", { text: `after · ${card.after}` }) : null,
  );
}

/** The round clock's side of the tab: the week, what, which card, how long,
 *  and the start. */
export function clockScreen(ctx) {
  const { el, optsClass } = ctx;
  const out = [weekLine(ctx)];
  if (ctx.boxing?.cards_error) out.push(el("p.card-error", { text: ctx.boxing.cards_error }));
  out.push(...todayRows(ctx));

  out.push(el("div.q", null,
    el("div.q-head", null, el("span.q-name", { text: "what" })),
    el(optsClass(MODES.map((m) => m.label)), null, ...MODES.map((m) =>
      el("button.opt", {
        class: setup.mode === m.value ? "on" : "",
        "aria-pressed": setup.mode === m.value,
        text: m.label,
        onclick: () => {
          const keep = cardOf(ctx)?.mode === m.value;
          pick(ctx, { mode: m.value, card: keep ? setup.card : null });
        },
      }))),
  ));

  if (!setup.mode) {
    out.push(...waiting(ctx));
    return out;
  }

  const cards = cardsFor(ctx, setup.mode);
  const card = cardOf(ctx);
  if (cards.length) {
    out.push(el("div.q", null,
      el("div.q-head", null,
        el("span.q-name", { text: "card" }),
        card ? el("button.q-link", {
          text: reading ? "close the card" : "read the card",
          "aria-expanded": reading,
          onclick: () => { reading = !reading; ctx.draw(); },
        }) : el("span.q-hint", { text: "one focus a round" }),
      ),
      el(optsClass(["none", ...cards.map((c) => c.name)]), null,
        el("button.opt", {
          class: !card ? "on" : "",
          "aria-pressed": !card,
          text: "none",
          onclick: () => pick(ctx, { card: null }),
        }),
        ...cards.map((c) =>
          el("button.opt", {
            class: card?.id === c.id ? "on" : "",
            "aria-pressed": card?.id === c.id,
            text: c.name,
            // A card brings its own timing: picking one clears a preset, so
            // the card runs as written unless you then pick another.
            onclick: () => pick(ctx, { card: c.id, timing: null }),
          })),
      ),
      card?.aim && !reading ? el("p.card-aim.under", { text: card.aim }) : null,
      card && reading ? cardView(ctx, card) : null,
    ));
  }

  const presets = ctx.boxing?.presets ?? [];
  const options = [
    ...(card ? [{ id: null, top: timing(card.rounds, card.round_s), sub: "as the card" }] : []),
    ...presets.map((p) => ({ id: p.id, top: timing(p.rounds, p.round_s), sub: p.name })),
    { id: "custom", top: "custom", sub: "set it" },
  ];
  const chosen = setup.timing ?? (card ? null : undefined);
  out.push(el("div.q", null,
    el("div.q-head", null,
      el("span.q-name", { text: "timing" }),
      timingOf(ctx) ? el("span.q-hint", { text: `rest ${mmss(timingOf(ctx).rest_s)}` }) : null,
    ),
    el("div.opts", null, ...options.map((o) =>
      el("button.opt.amt", {
        class: chosen === o.id ? "on" : "",
        "aria-pressed": chosen === o.id,
        onclick: () => pick(ctx, { timing: o.id }),
      },
        el("span.amt-n", { text: o.top }),
        el("span.amt-for", { text: o.sub }),
      ))),
    setup.timing === "custom" ? customRows(ctx) : null,
  ));

  const t = timingOf(ctx);
  out.push(el("button.go.commit.ring-start", {
    disabled: !t,
    text: t ? `start · ${timing(t.rounds, t.round_s)}` : "pick a timing",
    onclick: () => {
      if (!t) return;
      if (card?.fix && !String(setup.fix ?? "").trim()) {
        return void ctx.toast("what are you fixing?");
      }
      const plan = planOf({ mode: setup.mode, card, timing: t });
      openRing(plan, hooksFor(ctx));
    },
  }));
  out.push(...waiting(ctx));
  return out;
}

function customRows(ctx) {
  const { el } = ctx;
  const c = setup.custom;
  const set = (patch) => pick(ctx, { custom: { ...c, ...patch } });
  const caps = (values, field, fmt) =>
    el(values.length === 6 ? "div.opts.opts-6" : "div.opts.opts-5", null, ...values.map((v) =>
      el("button.opt.num", {
        class: c[field] === v ? "on" : "",
        "aria-pressed": c[field] === v,
        text: fmt(v),
        onclick: () => set({ [field]: v }),
      })));
  return el("div.custom", null,
    el("div.q-group", { text: "rounds" }),
    el("div.stepper", null,
      el("button.opt.num", { text: "−", "aria-label": "fewer rounds", onclick: () => set({ rounds: Math.max(1, c.rounds - 1) }) }),
      el("span.stepper-n", { text: String(c.rounds) }),
      el("button.opt.num", { text: "+", "aria-label": "more rounds", onclick: () => set({ rounds: Math.min(30, c.rounds + 1) }) }),
    ),
    el("div.q-group", { text: "round" }),
    caps(LENGTHS, "round_s", mmss),
    el("div.q-group", { text: "rest" }),
    caps(RESTS, "rest_s", mmss),
  );
}

function hooksFor(ctx) {
  return {
    today: ctx.today,
    onRound: () => ctx.drawWhenFree(),
    onLog: () => {
      side = "log";
      forDay = null;
      ctx.draw();
    },
    onDone: () => ctx.draw(),
  };
}

/** Reopen a clock the phone killed mid-run. Called once, at boot. */
export const resume = (ctx) => resumeRing(hooksFor(ctx));

/** The rounds the clock has timed that no session has carried yet. */
function waiting(ctx) {
  const { el } = ctx;
  const out = [];
  for (const day of draftDays(today(ctx))) {
    const list = roundsOn(day);
    const yesterday = day !== today(ctx);
    out.push(el("div.q.waiting", null,
      el("div.q-head", null,
        el("span.q-name", { text: yesterday ? "yesterday's rounds" : "timed today" }),
        el("span.q-hint", { text: yesterday ? "never logged" : "go up with the next session" }),
      ),
      el("p.waiting-line", { text: summary(list) }),
      el("button.go.small", {
        text: yesterday ? "log yesterday's session" : "log the session",
        onclick: () => {
          side = "log";
          forDay = day;
          ctx.draw();
        },
      }),
    ));
  }
  return out;
}

// --- on the session form ------------------------------------------------------------

/** What `log` will carry, for the form's day and kind. */
function carried(ctx, kind) {
  if (!CARRIES.has(kind)) return [];
  return clocked(formDay(ctx));
}

/** The button by `minutes`: the clock's span, printed with where it came
 *  from, and only filled on a tap. Null when the clock has timed nothing for
 *  the form's day. */
export function clockFill(ctx) {
  const span = clockSpan(roundsOn(formDay(ctx)));
  if (!span) return null;
  return { ...span, label: `use the clock · ${span.minutes} min` };
}

/** The rounds, and the spar card, inside the session form. Drawn once the
 *  session's kind is known to be one that carries rounds. */
export function logExtras(ctx, kind) {
  if (!CARRIES.has(kind)) {
    const waitingDays = draftDays(today(ctx)).filter((d) => roundsOn(d).length);
    return waitingDays.length && kind
      ? [ctx.el("p.box-note", { text: "the clock's rounds wait for a boxing or sparring session" })]
      : [];
  }
  const out = [roundsBlock(ctx, kind)];
  if (kind === "sparring") out.push(...spars.map((card, i) => sparBlock(ctx, card, i)));
  return out;
}

function roundsBlock(ctx, kind) {
  const { el, optsClass } = ctx;
  const day = formDay(ctx);
  const list = roundsOn(day);
  const held = heldBack.has(day);
  const yesterday = day !== today(ctx);
  return el("div.q.box-rounds", null,
    el("div.q-head", null,
      el("span.q-name", { text: "rounds" }),
      el("span.q-hint", { text: yesterday ? `for ${day} — yesterday` : "go up with this session" }),
    ),
    list.length
      ? el("div.box-clocked", { class: held ? "held" : "" },
          el("span.box-src", { text: "clock" }),
          el("span.box-sum", { text: summary(list) }),
          el("button.go.small", {
            text: held ? "include" : "not these",
            onclick: () => {
              if (held) heldBack.delete(day);
              else heldBack.add(day);
              ctx.draw();
            },
          }),
        )
      : null,
    ...typed.map((g, i) => typedRow(ctx, g, i)),
    el("div.q-group", { text: list.length ? "and by hand" : "by hand — no clock" }),
    el(optsClass(MODES.map((m) => m.label)), null, ...MODES
      .filter((m) => kind === "sparring" || m.value !== "spar")
      .map((m) =>
        el("button.opt", {
          text: `+ ${modeShort(m.value)}`,
          onclick: () => {
            typed = [...typed, { mode: m.value, count: 1, round_s: null }];
            ctx.draw();
          },
        }))),
  );
}

function typedRow(ctx, g, i) {
  const { el } = ctx;
  const set = (patch) => {
    typed = typed.map((x, j) => (j === i ? { ...x, ...patch } : x));
    ctx.draw();
  };
  return el("div.box-typed", null,
    el("div.box-typed-head", null,
      el("span.box-src", { text: "typed" }),
      el("span.box-mode", { text: modeLabel(g.mode) }),
      el("div.stepper", null,
        el("button.opt.num", { text: "−", "aria-label": "one fewer", onclick: () => (g.count <= 1
          ? (typed = typed.filter((_, j) => j !== i), ctx.draw()) : set({ count: g.count - 1 })) }),
        el("span.stepper-n", { text: String(g.count) }),
        el("button.opt.num", { text: "+", "aria-label": "one more", onclick: () => set({ count: Math.min(30, g.count + 1) }) }),
      ),
    ),
    el("div.opts.opts-6", { class: g.round_s ? "" : "ask" }, ...LENGTHS.map((v) =>
      el("button.opt.num", {
        class: g.round_s === v ? "on" : "",
        "aria-pressed": g.round_s === v,
        text: mmss(v),
        onclick: () => set({ round_s: v }),
      }))),
  );
}

const STRENGTH = { 1: "much weaker", 2: "weaker", 3: "even", 4: "stronger", 5: "much stronger" };
const SELF = { 1: "poor", 2: "off", 3: "ok", 4: "good", 5: "sharp" };
const SPAR_LENGTHS = [75, 90, 120, 180];

function sparBlock(ctx, card, i) {
  const { el } = ctx;
  const bad = sparBad.get(i) ?? new Set();
  const set = (patch, redraw = true) => {
    spars = spars.map((c, j) => (j === i ? { ...c, ...patch } : c));
    if (bad.size) for (const k of Object.keys(patch)) bad.delete(k);
    if (redraw) ctx.draw();
  };
  const scale = (field, title, anchors) =>
    el("div.spar-q", { class: bad.has(field) ? "bad" : "" },
      el("div.spar-k", null,
        el("span", { text: title }),
        card[field] ? el("span.q-hint", { text: anchors[card[field]] }) : null,
      ),
      el("div.opts.opts-5", null, ...[1, 2, 3, 4, 5].map((n) =>
        el("button.opt.num", {
          class: card[field] === n ? "on" : "",
          "aria-pressed": card[field] === n,
          text: String(n),
          onclick: () => set({ [field]: card[field] === n ? null : n }),
        }))),
    );

  const name = el("input.amount", {
    type: "text", value: card.opponent, maxlength: 40, placeholder: "who", "aria-label": "partner",
    autocomplete: "off", autocapitalize: "words", enterkeyhint: "done",
  });
  name.addEventListener("input", () => set({ opponent: name.value }, false));
  const film = el("input.amount", {
    type: "url", value: card.film, placeholder: "film link — optional", "aria-label": "film link",
    autocomplete: "off", autocapitalize: "none", inputmode: "url", class: bad.has("film") ? "bad" : "",
  });
  film.addEventListener("input", () => { set({ film: film.value }, false); film.classList.remove("bad"); });
  const note = el("input.amount", {
    type: "text", value: card.note, maxlength: 200, placeholder: "notes on the bout — optional",
    "aria-label": "notes on the bout", autocomplete: "off", autocapitalize: "sentences", enterkeyhint: "done",
  });
  note.addEventListener("input", () => set({ note: note.value }, false));

  const fromClock = sparFromClock(roundsOn(formDay(ctx)));
  const recent = (ctx.boxing?.opponents ?? []).slice(0, 6);

  return el("div.q.spar", null,
    el("div.q-head", null,
      el("span.q-name", { text: spars.length > 1 ? `spar card ${i + 1}` : "spar card" }),
      spars.length > 1
        ? el("button.q-link", { text: "remove", onclick: () => { spars = spars.filter((_, j) => j !== i); sparBad = new Map(); ctx.draw(); } })
        : el("span.q-hint", { text: "one per partner" }),
    ),
    el("div.spar-q", null,
      el("div.spar-k", null, el("span", { text: "partner" })),
      el("div.row", null, name),
      recent.length
        ? el("div.opts.spar-names", null, ...recent.map((who) =>
            el("button.opt", {
              class: card.opponent === who ? "on" : "",
              text: who,
              onclick: () => set({ opponent: card.opponent === who ? "" : who }),
            })))
        : null,
    ),
    scale("strength", "their strength", STRENGTH),
    el("div.spar-q", { class: bad.has("rounds") || bad.has("round_s") ? "bad" : "" },
      el("div.spar-k", null,
        el("span", { text: "rounds × length" }),
        card.rounds_source === "clock" ? el("span.q-hint", { text: "from the clock" }) : null,
      ),
      el("div.opts.opts-6", null, ...[1, 2, 3, 4, 5, 6].map((n) =>
        el("button.opt.num", {
          class: card.rounds === n ? "on" : "",
          "aria-pressed": card.rounds === n,
          text: String(n),
          onclick: () => set({ rounds: n, rounds_source: "typed" }),
        }))),
      el("div.opts.opts-4", null, ...SPAR_LENGTHS.map((s) =>
        el("button.opt.num", {
          class: card.round_s === s ? "on" : "",
          "aria-pressed": card.round_s === s,
          text: mmss(s),
          onclick: () => set({ round_s: s, rounds_source: "typed" }),
        }))),
      fromClock
        ? el("button.go.small.spar-clock", {
            text: `from the clock · ${timing(fromClock.rounds, fromClock.round_s)}`,
            onclick: () => set({ ...fromClock, rounds_source: "clock" }),
          })
        : null,
    ),
    scale("offense", "your offense", SELF),
    scale("defense", "your defense", SELF),
    scale("cardio", "your cardio", SELF),
    el("div.spar-q", { class: bad.has("head") ? "bad" : "" },
      el("div.spar-k", null, el("span", { text: "hard shots to the head" }), el("span.q-hint", { text: "rough count" })),
      el("div.opts.opts-5", null, ...HEAD.map((h) =>
        el("button.opt.num", {
          class: card.head === h ? "on" : "",
          "aria-pressed": card.head === h,
          text: h,
          onclick: () => set({ head: card.head === h ? null : h }),
        }))),
    ),
    el("div.spar-q", null, el("div.row", null, film)),
    el("div.spar-q", null, el("div.row", null, note)),
    i === spars.length - 1
      ? el("button.go.small.spar-more", { text: "+ another partner", onclick: () => { spars = [...spars, blankSpar()]; ctx.draw(); } })
      : null,
  );
}

const FIELD_WORDS = {
  strength: "their strength", rounds: "rounds", round_s: "round length", offense: "offense",
  defense: "defense", cardio: "cardio", head: "head shots", film: "the film link",
};

/**
 * What a session logged now carries: `{ rounds, spars, error, day }`. `error`
 * is a sentence for the toast when a spar card is half-filled -- refused
 * rather than dropped, the rule the lift boxes follow, because the numbers on
 * it are the part you cannot reconstruct tomorrow.
 */
export function collect(ctx, kind) {
  const day = formDay(ctx);
  const rounds = [...carried(ctx, kind), ...(CARRIES.has(kind) ? typedEntries(typed) : [])].map(roundEntry);
  const incomplete = CARRIES.has(kind) ? typed.find((g) => !g.round_s) : null;
  if (incomplete) return { error: `how long were the ${modeShort(incomplete.mode)} rounds?` };
  const out = [];
  if (kind === "sparring") {
    sparBad = new Map();
    for (const [i, card] of spars.entries()) {
      if (!sparTouched(card)) continue;
      const { entry, missing } = sparEntry(card);
      if (missing) {
        sparBad.set(i, new Set(missing));
        ctx.draw();
        const rest = missing.filter((m) => m !== "film");
        if (!rest.length) return { error: "the film link is not a link — fix it or clear it" };
        return { error: `finish the spar card: ${rest.map((m) => FIELD_WORDS[m] ?? m).join(", ")}` };
      }
      out.push(entry);
    }
  }
  // A fix-it card's rounds carry what they fixed onto the session.
  const fixed = rounds.some((r) => r.card && cardById(ctx, r.card)?.fix);
  const fix = fixed ? String(setup.fix ?? "").trim().slice(0, 120) || null : null;
  return {
    rounds: rounds.slice(0, 60), spars: out, day, fix,
    clockDay: carried(ctx, kind).length ? day : null,
  };
}

/** After `log`: the clock's rounds are in the queue now, so off the draft. */
export function logged(ctx, { clockDay, fix }) {
  if (clockDay) clearRounds(clockDay, today(ctx));
  // The thing fixed went up with the session; the next fix-it day is a new one.
  if (fix) {
    setup = { ...setup, fix: "" };
    saveSetup();
  }
  heldBack = new Set();
  typed = [];
  spars = [blankSpar()];
  sparBad = new Map();
  forDay = null;
  // The side stays where it is: the row just logged is on this one.
}

/** One round off the draft -- for the rows the clock wrote by mistake. */
export const forgetRound = (ctx, day, key) => { dropRound(day, key, today(ctx)); ctx.draw(); };

// --- the list ----------------------------------------------------------------------

/** `mitts 6 × 2:00 · spar vs Sam` for a session row, from the queued body or
 *  the laptop's rows. */
export function sessionExtra(ctx, entry) {
  const rounds = entry.rounds
    ?? (ctx.boxing?.rounds_today ?? []).filter((r) => r.session_id === entry.id);
  const sparsOf = entry.spars
    ?? (ctx.boxing?.spars_recent ?? []).filter((s) => s.session_id === entry.id);
  const bits = [];
  if (rounds.length) bits.push(summary(rounds));
  for (const s of sparsOf) bits.push(`spar${s.opponent ? ` vs ${s.opponent}` : ""}${s.film ? " · film" : ""}`);
  return bits.join(" · ");
}

/** The week's spars that have no film yet, each with a box for the link -- it
 *  comes later, from whoever held the phone. */
export function filmRows(ctx) {
  const { el } = ctx;
  const missing = (ctx.boxing?.spars_recent ?? []).filter((s) => !s.film);
  return missing.map((s) => {
    const box = el("input.amount", {
      type: "url", value: filmTyping.get(s.id) ?? "", placeholder: "paste the film link",
      "aria-label": `film for the spar${s.opponent ? ` with ${s.opponent}` : ""}`,
      autocomplete: "off", autocapitalize: "none", inputmode: "url",
    });
    box.addEventListener("input", () => { filmTyping.set(s.id, box.value); box.classList.remove("bad"); });
    return el("div.q.film", null,
      el("div.q-head", null,
        el("span.q-name", { text: "film" }),
        el("span.q-hint", { text: [s.opponent ? `the spar with ${s.opponent}` : "a spar", s.date === today(ctx) ? "today" : s.date].join(" · ") }),
      ),
      el("div.row", null, box, el("button.go", {
        text: "add",
        onclick: () => {
          const link = String(filmTyping.get(s.id) ?? "").trim();
          if (!link || !filmOk(link)) {
            box.classList.add("bad");
            return void ctx.toast("that is not a link");
          }
          if (ctx.send("/api/spar/film", { spar_id: s.id, film: link }, "film link")) filmTyping.delete(s.id);
        },
      })),
    );
  });
}

// --- the morning after ---------------------------------------------------------------

const AFTER = ["headache", "neck"];

/**
 * The feel log's symptom rows, with headache and neck lifted to the top the
 * morning after a spar -- the same chips, the same grades, under a heading that
 * says why. Not a question of its own: not tapping is still the answer "none",
 * as it is for every symptom.
 */
export function sparFirst(groups, sparred) {
  if (!sparred) return groups;
  const lifted = groups.flatMap(([, rows]) => rows).filter(([, value]) => AFTER.includes(value))
    .sort((a, b) => AFTER.indexOf(a[1]) - AFTER.indexOf(b[1]));
  return [
    ["after yesterday's spar", lifted],
    ...groups.map(([group, rows]) => [group, rows.filter(([, value]) => !AFTER.includes(value))])
      .filter(([, rows]) => rows.length),
  ];
}
