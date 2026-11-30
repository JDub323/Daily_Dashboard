// The test tab: a weekly test day, entered as it is done.
//
// On testday.toml's weekday, in the test window, under thirty minutes, his own kit. One card per
// test in the order testday.toml lists them (the order to run them), then the
// body map re-rated. Each card saves on its own, into the queue, so a test day
// abandoned halfway keeps the half that was done and a resend is the same row
// (`POST /api/testday` upserts by date, test and side).
//
// The point of the screen is the line under each box: the change from last
// time and from the first time, drawn as the number is typed. It is worked out
// here from the cached days plus the queue (`testday.js`), so it shows in a
// gym with no signal. The Capacity hex those numbers become is the laptop's.
//
// Drawn with the `el` the app hands over in `ctx`, so it wears the app's own
// controls; nothing here imports from `web/app`. `ctx` is `{ el, draw, toast,
// send, today, panel, queued, meals, now }`: `panel` the last `TestPanel` (or
// null), `queued()` the queue's `/api/testday` entries, `meals()` today's meals
// with their minutes.

import {
  asymmetry, delta, deltaWords, history, hoursSinceEating, parseValue, partsOf, RERATE,
  RERATE_UNIT, resultOn, withQueued,
} from "./testday.js";

/** What is in a box and not yet saved, keyed `test|part`. Memory only: it is
 *  there so a redraw cannot empty a box under you. */
const typing = new Map();
/** The re-rate's steppers before save, by region. */
const rerate = new Map();

const key = (test, part) => `${test}|${part}`;
const trim = (n) => String(Math.round(n * 100) / 100);
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const day = (iso) => `${Number(iso.slice(8, 10))} ${MONTHS[Number(iso.slice(5, 7)) - 1]}`;
const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const weekday = (iso) => WEEKDAYS[new Date(`${iso}T12:00:00`).getDay()];
const nice = (id) => id.replace(/_(left|right)$/, (_, s) => ` ${s[0]}`).replace(/_/g, " ");
const SIDE = { left: "L", right: "R", "": "" };

/**
 * The line under a box: last time and first time, each with its change.
 * Written into `node` rather than drawn, so typing never rebuilds the card.
 */
function compare(ctx, node, spec, part, typed, days, date) {
  const { last, first } = history(days, spec.id, part, spec.unit, date);
  node.replaceChildren();
  node.className = "td-cmp";
  if (!last) {
    node.textContent = typed == null ? "first time: this is the baseline" : "baseline";
    return;
  }
  const bit = (label, ref) => {
    const d = typed == null ? null : delta(typed, ref.value, spec.better);
    return ctx.el(`span.td-d${d?.good === true ? ".good" : d?.good === false ? ".bad" : ""}`, null,
      ctx.el("span.td-ref", { text: `${label} ${trim(ref.value)} · ${day(ref.date)}` }),
      d ? ctx.el("span.td-chg", { text: ` ${deltaWords(d)}` }) : null,
    );
  };
  node.append(bit("last", last));
  if (first.date !== last.date) node.append(bit("first", first));
}

/** Left against right, said once both are typed, red past the test's limit. */
function sideLine(node, spec, values) {
  if (spec.asymmetry == null) return;
  const apart = asymmetry(values.left, values.right);
  node.className = `td-side${apart != null && apart > spec.asymmetry ? " bad" : ""}`;
  node.textContent = apart == null
    ? ""
    : `L ${trim(values.left)} · R ${trim(values.right)} — ${Math.round(apart)}% apart`
      + (apart > spec.asymmetry ? `, past ${spec.asymmetry}%` : "");
}

function stateHint(ctx, rows) {
  if (!rows.length) return null;
  return rows.some((r) => r.queued)
    ? ctx.el("span.q-hint.queued", { text: "queued" })
    : ctx.el("span.q-hint", { text: "saved ✓" });
}

/** One test's card: a box per part, its comparison, and save. */
function testCard(ctx, spec, days, date) {
  const parts = partsOf(spec);
  const saved = Object.fromEntries(parts.map((part) => [part, resultOn(days, date, spec.id, part)]));
  const values = {};
  const side = ctx.el("div.td-side");
  const boxes = parts.map((part) => {
    const held = typing.get(key(spec.id, part));
    const text = held ?? (saved[part] ? trim(saved[part].value) : "");
    const box = ctx.el("input.amount", {
      type: "text",
      inputmode: "decimal",
      value: text,
      placeholder: part ? `${SIDE[part]} · ${spec.unit}` : spec.unit,
      "aria-label": `${spec.name}${part ? ` ${part}` : ""}`,
    });
    const line = ctx.el("div.td-cmp");
    const read = () => {
      const value = parseValue(box.value);
      values[part] = value ?? null;
      compare(ctx, line, spec, part, value ?? null, days, date);
      sideLine(side, spec, values);
    };
    box.addEventListener("input", () => {
      box.classList.remove("bad");
      typing.set(key(spec.id, part), box.value);
      read();
    });
    read();
    return { part, box, line };
  });

  const save = () => {
    const results = [];
    for (const { part, box } of boxes) {
      const value = parseValue(box.value);
      if (value === null) return void box.classList.add("bad");
      if (value === undefined) {
        if (saved[part]) results.push({ test: spec.id, part, value: null });
        continue;
      }
      results.push({ test: spec.id, part, value });
    }
    if (!results.length) return void boxes[0].box.classList.add("bad");
    for (const { part } of boxes) typing.delete(key(spec.id, part));
    ctx.send("/api/testday", { results }, spec.name);
  };

  return ctx.el("div.q.td-test", { "data-test": spec.id },
    ctx.el("div.q-head", null,
      ctx.el("span.q-name", { text: spec.name }),
      ctx.el("span.q-hint", { text: spec.unit }),
      stateHint(ctx, parts.map((part) => saved[part]).filter(Boolean)),
    ),
    spec.how ? ctx.el("p.td-how", { text: spec.how }) : null,
    ctx.el("div.row", null, ...boxes.map(({ box }) => box), ctx.el("button.go", { text: "save", onclick: save })),
    ...boxes.map(({ part, line }) => (part
      ? ctx.el("div.td-part", null, ctx.el("span.td-side-k", { text: SIDE[part] }), line)
      : line)),
    side,
  );
}

/** Sleep, time since eating, and what was held fixed — once a day. */
function conditionsCard(ctx, test, days, date) {
  const today = days.find((d) => d.date === date);
  const fed = hoursSinceEating(ctx.meals(), ctx.now());
  const field = (name, label, start, unit, hint, max) => {
    const held = typing.get(key("@", name));
    const box = ctx.el("input.amount", {
      type: "text",
      inputmode: "decimal",
      value: held ?? (today?.[name] != null ? trim(today[name]) : start != null ? trim(start) : ""),
      placeholder: unit,
      "aria-label": label,
    });
    box.addEventListener("input", () => {
      box.classList.remove("bad");
      typing.set(key("@", name), box.value);
    });
    return { name, box, max, cell: ctx.el("label.td-cond", null,
      ctx.el("span.td-cond-k", { text: label }), box,
      ctx.el("span.td-cond-hint", { text: hint }),
    ) };
  };
  const sleep = field("sleep_h", "slept", test.sleep_watch, "h",
    today?.sleep_h != null ? "" : test.sleep_watch != null ? "from the watch" : "last night", 16);
  const eat = field("fed_h", "since eating", fed, "h",
    today?.fed_h != null ? "" : fed != null ? "from your meals" : "hours", 24);
  const note = ctx.el("input.amount.td-note", {
    type: "text",
    value: typing.get(key("@", "note")) ?? today?.note ?? "",
    placeholder: "held fixed: speed, incline, ball, plate",
    "aria-label": "note",
    maxlength: 280,
  });
  note.addEventListener("input", () => typing.set(key("@", "note"), note.value));

  const save = () => {
    const body = {};
    for (const { name, box, max } of [sleep, eat]) {
      const value = parseValue(box.value, max);
      if (value === null) return void box.classList.add("bad");
      if (value !== undefined) body[name] = value;
    }
    if (note.value.trim() || today?.note) body.note = note.value.trim();
    if (!Object.keys(body).length) return void sleep.box.classList.add("bad");
    for (const name of ["sleep_h", "fed_h", "note"]) typing.delete(key("@", name));
    ctx.send("/api/testday", body, "test conditions");
  };
  const set = today && (today.sleep_h != null || today.fed_h != null || today.note);
  return ctx.el("div.q.td-conds", null,
    ctx.el("div.q-head", null,
      ctx.el("span.q-name", { text: "before you start" }),
      set ? ctx.el(`span.q-hint${today.queued ? ".queued" : ""}`, { text: today.queued ? "queued" : "saved ✓" }) : null,
    ),
    ctx.el("div.td-cond-row", null, sleep.cell, eat.cell),
    ctx.el("div.row", null, note, ctx.el("button.go", { text: "save", onclick: save })),
  );
}

/** The body map, re-rated: every region, one step of half a point at a time. */
function rerateCard(ctx, test, days, date) {
  if (!test.regions.length) return null;
  const savedToday = test.regions.filter((r) => resultOn(days, date, RERATE, r.id));
  const rows = test.regions.map((region) => {
    const todays = resultOn(days, date, RERATE, region.id);
    const before = history(days, RERATE, region.id, RERATE_UNIT, date).last?.value ?? region.file_health;
    const value = rerate.get(region.id) ?? todays?.value ?? before ?? null;
    const set = (next) => {
      rerate.set(region.id, Math.max(0, Math.min(10, next)));
      ctx.draw();
    };
    const down = value != null && before != null && test.rerate_drop != null
      && before - value >= test.rerate_drop;
    const moved = value != null && before != null && value !== before;
    return ctx.el(`div.td-region${down ? ".bad" : moved ? ".moved" : ""}`, null,
      ctx.el("span.td-region-k", { text: nice(region.id) }),
      ctx.el("button.opt.td-step", {
        text: "−", "aria-label": `${nice(region.id)} down`,
        onclick: () => set((value ?? 10) - 0.5),
      }),
      ctx.el("span.td-region-v", { text: value == null ? "–" : trim(value) }),
      ctx.el("button.opt.td-step", {
        text: "+", "aria-label": `${nice(region.id)} up`,
        onclick: () => set((value ?? 0) + 0.5),
      }),
      ctx.el("span.td-region-was", {
        text: moved ? `was ${trim(before)}${down ? " — flagged" : ""}` : "",
      }),
    );
  });
  const save = () => {
    const results = test.regions
      .map((region) => {
        const todays = resultOn(days, date, RERATE, region.id);
        const before = history(days, RERATE, region.id, RERATE_UNIT, date).last?.value ?? region.file_health;
        const value = rerate.get(region.id) ?? todays?.value ?? before;
        return value == null ? null : { test: RERATE, part: region.id, value };
      })
      .filter(Boolean);
    if (!results.length) return;
    rerate.clear();
    ctx.send("/api/testday", { results }, "body map");
  };
  return ctx.el("div.q.td-rerate", null,
    ctx.el("div.q-head", null,
      ctx.el("span.q-name", { text: "body map" }),
      ctx.el("span.q-hint", { text: "0–10, how it is now" }),
      stateHint(ctx, savedToday.map((r) => resultOn(days, date, RERATE, r.id))),
    ),
    ctx.el("p.td-how", { text: "Move only what moved; save rates them all." }),
    ...rows,
    ctx.el("button.go.commit", { text: "save the body map", onclick: save }),
  );
}

/** The tab. */
export function testScreen(ctx) {
  const test = ctx.panel;
  const date = ctx.today();
  const head = ctx.el("div.td-head", null,
    ctx.el("div.td-title", { text: `test day · ${weekday(date)} ${day(date)}` }),
    test?.window || test?.minutes
      ? ctx.el("div.td-window", {
          text: [test.window, test.minutes ? `about ${test.minutes} min` : null].filter(Boolean).join(" · "),
        })
      : null,
  );
  if (!test) {
    return [head, ctx.el("p.empty", { text: "the laptop has not sent the battery yet — open this once with it reachable" })];
  }
  if (test.error) return [head, ctx.el("p.td-error", { text: test.error })];
  const days = withQueued(test.days, ctx.queued());
  return [
    head,
    conditionsCard(ctx, test, days, date),
    ...test.protocol.map((spec) => testCard(ctx, spec, days, date)),
    rerateCard(ctx, test, days, date),
  ];
}
