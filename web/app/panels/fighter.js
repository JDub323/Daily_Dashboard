// The fighter tab: who is training, for what, and what is in the way.
//
// Facts only — his rule for the profile. Nothing on this tab explains itself;
// the one exception is the "why" box behind each stat's name on the hexes,
// which is the Stats tab of the design page, one stat at a time, and only when
// asked for.
//
// Six panels, one payload. `GET /api/athlete` joins athlete.toml (the slow
// facts) to the database (anything with a date and a number), and every panel
// here draws a part of that one answer. It is fetched once per day and again
// whenever the health slice moves, because that is how a weigh-in typed on
// the phone reaches the laptop: `pulse.js` puts a changed health panel, and
// this tab hears about it here rather than through a table in main.js.
//
// Every number says where it came from — `file` (athlete.toml), `typed` (a
// hand entry in the database), `watch` — because those are not equally
// believable, and a figure that does not say is one you have to remember.

import * as api from "../api.js";
import { el, mount, svg } from "../dom.js";
import { rerender } from "../panel.js";
import { subscribe } from "../store.js";
import { openModal } from "../ui.js";

// --- the payload ----------------------------------------------------------------

let cache = null;

/** The profile for today, fetched once and shared by every panel here. A
 *  failed fetch is forgotten, so the harness's retry button really retries. */
function profile() {
  const date = api.today();
  if (!cache || cache.date !== date) {
    const promise = api.get("/api/athlete", { date });
    promise.catch(() => {
      if (cache?.promise === promise) cache = null;
    });
    cache = { date, promise };
  }
  return cache.promise;
}

const IDS = ["fighter", "fighter-card", "fighter-weight", "fighter-stats", "fighter-body", "fighter-train"];

subscribe((keys) => {
  if (!keys.includes("health")) return;
  cache = null;
  for (const id of IDS) rerender(id);
});

/** Draw a panel off the profile, or say once — on the hero — why there is none. */
function off(draw) {
  return async (node) => {
    const p = await profile();
    if (p.state !== "ok") return mount(node);
    mount(node, draw(p));
  };
}

// --- words ------------------------------------------------------------------------

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const parse = (iso) => new Date(`${iso}T00:00:00`);
const day = (iso) => `${Number(iso.slice(8, 10))} ${MONTHS[Number(iso.slice(5, 7)) - 1]}`;
const clock = (s) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
const trim = (n) => String(Math.round(n * 10) / 10);
const feet = (inches) => `${Math.floor(inches / 12)}′${Math.round(inches % 12)}″`;

/** A small provenance stamp. */
const from = (source) => el(`span.src.src-${source}`, { text: source });

// --- the tale of the tape: the hero ----------------------------------------------

/** `{bench: {max: 225, 5: 175}, squat: {...}}` from `bench_max = 225`… */
function lifts(numbers) {
  const out = {};
  for (const [key, value] of Object.entries(numbers?.lifts ?? {})) {
    const at = key.lastIndexOf("_");
    (out[key.slice(0, at)] ??= {})[key.slice(at + 1)] = value;
  }
  return out;
}

function liftCell(name, figures) {
  const reps = Object.keys(figures).filter((k) => /^\d+$/.test(k)).sort((a, b) => a - b);
  const top = figures.max ?? null;
  const set = reps.length ? `${trim(figures[reps[0]])} × ${reps[0]}` : null;
  const value = top != null ? trim(top) : set ?? trim(figures.best);
  const sub = [
    top != null ? "max" : null,
    top != null && set ? set : null,
    figures.best != null && top == null ? `best ${trim(figures.best)}` : null,
  ].filter(Boolean).join(" · ");
  return { label: name, value, sub, source: "file" };
}

function tape(p) {
  const a = p.athlete;
  const rec = p.record;
  const w = p.weight;
  const watch = p.watch;
  const past = rec.bout.at(-1);
  const cells = [
    { label: "height", value: feet(a.height_in), sub: `${a.stance} · ${a.hand}-handed`, source: "file" },
    a.reach_in != null
      ? { label: "reach", value: `${trim(a.reach_in)}″`, source: "file" }
      : { label: "reach", value: null, sub: "not measured", source: "file" },
    {
      label: "age", value: String(a.age), source: "file",
      sub: [a.lifting_since_age != null ? `lifting since ${a.lifting_since_age}` : null,
        a.seasons ? `season ${a.seasons}` : null].filter(Boolean).join(" · "),
    },
    { label: "record", value: `${rec.wins}–${rec.losses}`, sub: a.style, source: "file" },
    w.now_lb != null
      ? {
          label: "weight", value: trim(w.now_lb), unit: "lb", source: w.points.at(-1)?.source ?? "typed",
          sub: w.rate_lb_week != null
            ? `${w.rate_lb_week > 0 ? "+" : ""}${w.rate_lb_week.toFixed(2)} lb a week`
            : "",
        }
      : { label: "weight", value: null, sub: "not enough weigh-ins", source: "typed" },
    {
      label: "class", value: trim(w.class_lb), source: "file",
      sub: past?.weigh_in_lb ? `${trim(past.weigh_in_lb)} at the ${past.year} weigh-in` : "",
    },
    watch.resting_hr
      ? { label: "resting hr", value: String(Math.round(watch.resting_hr.value)), unit: "bpm",
          sub: `${watch.resting_hr.count}-night mean`, source: watch.resting_hr.source }
      : { label: "resting hr", value: null, sub: "no watch data", source: "watch" },
    watch.vo2max
      ? { label: "vo2max", value: trim(watch.vo2max.value),
          sub: `estimate · ${day(watch.vo2max.date)}`, source: watch.vo2max.source }
      : { label: "vo2max", value: null, sub: "no watch data", source: "watch" },
    watch.sleep_hours
      ? { label: "sleep", value: trim(watch.sleep_hours.value), unit: "h",
          sub: `28-day mean · ${watch.sleep_hours.count} nights`, source: watch.sleep_hours.source }
      : { label: "sleep", value: null, sub: "no watch data", source: "watch" },
    ...Object.entries(lifts(p.numbers)).map(([name, figures]) => liftCell(name, figures)),
  ];

  return el("dl.tape", null,
    ...cells.map((cell) =>
      el(`div.tape-cell${cell.value == null ? ".tape-blank" : ""}`, null,
        el("dt.row.spread", null, el("span", { text: cell.label }), from(cell.source)),
        el("dd", null,
          cell.value != null ? el("span.tape-value", { text: cell.value }) : null,
          cell.unit ? el("span.figure-unit", { text: ` ${cell.unit}` }) : null,
        ),
        cell.sub ? el("small", { text: cell.sub }) : null,
      ),
    ),
  );
}

const hero = {
  id: "fighter",
  title: "fighter",
  tab: "fighter",
  slot: "hero",
  hero: true,
  async render(node) {
    const p = await profile();
    if (p.state === "missing") {
      return mount(node, el("div.faint.gap", {
        text: `no ${p.file} yet — copy athlete.example.toml beside it and fill it in.`,
      }));
    }
    if (p.state === "invalid") {
      return mount(node, el("div.verdict-line.bad", { text: `${p.file} does not load: ${p.error}` }));
    }
    const t = p.tournament;
    const next = p.card.find((b) => b.days_out != null);
    mount(node,
      el("div.figure-row", null,
        next ? el("span.figure", { text: String(next.days_out) }) : null,
        next ? el("span.figure-unit", { text: `days to bout ${next.n}` }) : null,
        el("span.figure-label", { text: t.name || "no tournament" }),
        el("span.figure-label", { text: `as of ${day(p.as_of)}` }),
      ),
      tape(p),
    );
  },
};

// --- the fight card ----------------------------------------------------------------

const card = {
  id: "fighter-card",
  title: "fight card",
  tab: "fighter",
  slot: "grid",
  span: 2,
  render: off((p) => {
    const t = p.tournament;
    return el("div.fight-card", null,
      el("table.card-table", null,
        el("thead", null, el("tr", null,
          ...["bout", "date", "rounds", "rest", "out"].map((h) => el("th", { text: h })),
        )),
        el("tbody", null,
          ...p.card.map((b) =>
            el(`tr${b.days_out == null ? ".card-past" : ""}`, null,
              el("td.value", { text: String(b.n) }),
              el("td", { text: `${b.confirmed ? "" : "~"}${day(b.date)}` }),
              el("td", { text: `${b.rounds} × ${clock(b.round_s)}` }),
              el("td", { text: clock(b.rest_s) }),
              el("td.value", { text: b.days_out == null ? "done" : `${b.days_out} d` }),
            ),
          ),
        ),
      ),
      el("div.card-weighins", null,
        ...p.card.filter((b) => b.weigh_in).map((b) =>
          el("div.small", null, el("span.faint", { text: `weigh-in ${b.n} ` }), b.weigh_in),
        ),
      ),
      el("div.divider.small.dim", {
        text: [
          t.format,
          t.wins_to_title ? `${t.wins_to_title} wins take the class` : null,
          `${t.gloves_oz} oz${t.headgear ? ", headgear" : ""}`,
        ].filter(Boolean).join(" · "),
      }),
      t.good || t.goal
        ? el("div.small.dim", { text: [t.good && `good: ${t.good}`, t.goal && `goal: ${t.goal}`].filter(Boolean).join(" · ") })
        : null,
      p.card.some((b) => !b.confirmed) ? el("div.faint", { text: "~ not announced" }) : null,
    );
  }),
};

// --- the weight ------------------------------------------------------------------

/** Seven-day means, broken wherever the scale went a week unread. */
function means(points) {
  const runs = [];
  let run = [];
  points.forEach((point, i) => {
    const t = parse(point.date).getTime();
    const week = points.filter((q) => {
      const k = (t - parse(q.date).getTime()) / 864e5;
      return k >= 0 && k < 7;
    });
    if (week.length < 3) {
      if (run.length) runs.push(run);
      run = [];
      return;
    }
    const prev = run.at(-1);
    if (prev && (t - prev.t) / 864e5 > 7) {
      runs.push(run);
      run = [];
    }
    run.push({ t, lb: week.reduce((s, q) => s + q.lb, 0) / week.length });
    if (i === points.length - 1) runs.push(run);
  });
  return runs.filter((r) => r.length > 1);
}

function weightChart(w, todayIso) {
  const W = 640, H = 210, X0 = 40, X1 = W - 12, Y0 = 16, Y1 = H - 22;
  const last = w.bouts.at(-1) ?? w.walk_around_by ?? todayIso;
  const t0 = w.points.length ? parse(w.points[0].date).getTime() : parse(todayIso).getTime() - 90 * 864e5;
  const t1 = parse(last).getTime() + 5 * 864e5;
  const classed = w.class_lb > 0;
  const values = [
    ...w.points.map((p) => p.lb),
    ...(classed ? [w.class_lb] : []),
    ...(w.walk_around_lb != null ? [w.walk_around_lb] : []),
  ];
  if (!values.length) values.push(0, 1);
  const lo = Math.floor(Math.min(...values) - 1), hi = Math.ceil(Math.max(...values) + 1);
  const x = (iso) => X0 + ((parse(iso).getTime() - t0) / (t1 - t0)) * (X1 - X0);
  const xt = (t) => X0 + ((t - t0) / (t1 - t0)) * (X1 - X0);
  const y = (lb) => Y1 - ((lb - lo) / (hi - lo)) * (Y1 - Y0);

  const step = hi - lo > 12 ? 5 : 2;
  const grid = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) grid.push(v);

  const months = [];
  const m = new Date(t0);
  m.setDate(1);
  m.setMonth(m.getMonth() + 1);
  while (m.getTime() < t1) {
    months.push(new Date(m));
    m.setMonth(m.getMonth() + 1);
  }

  const glide = w.now_lb != null && w.walk_around_lb != null && w.walk_around_by
    ? [[x(todayIso), y(w.now_lb)], [x(w.walk_around_by), y(w.walk_around_lb)], [x(last), y(w.walk_around_lb)]]
    : null;

  return svg("svg.weight-chart", { viewBox: `0 0 ${W} ${H}`, role: "img",
    "aria-label": `Morning weight against the ${w.class_lb} lb class, with a glide path to ${w.walk_around_lb}` },
    ...grid.map((v) => svg("g", null,
      svg("line.grid-line", { x1: X0, x2: X1, y1: y(v), y2: y(v) }),
      svg("text.axis", { x: X0 - 6, y: y(v) + 3, "text-anchor": "end", text: String(v) }),
    )),
    ...months.map((d) => svg("text.axis", { x: xt(d.getTime()) + 2, y: H - 6, text: MONTHS[d.getMonth()] })),
    classed ? svg("line.class-line", { x1: X0, x2: X1, y1: y(w.class_lb), y2: y(w.class_lb) }) : null,
    classed ? svg("text.axis.class-label", { x: X0 + 4, y: y(w.class_lb) + 12, text: `${trim(w.class_lb)} class` }) : null,
    ...w.bouts.map((b, i) => svg("g", null,
      svg("line.bout-line", { x1: x(b), x2: x(b), y1: Y0, y2: Y1 }),
      svg("text.axis.bout-label", { x: x(b), y: Y0 - 4, "text-anchor": "middle", text: `B${i + 1}` }),
    )),
    svg("line.today-line", { x1: x(todayIso), x2: x(todayIso), y1: Y0, y2: Y1 }),
    glide ? svg("polyline.glide", { points: glide.map((pt) => pt.join(",")).join(" ") }) : null,
    glide ? svg("text.axis", {
      x: glide[1][0], y: glide[1][1] - 6, "text-anchor": "middle",
      text: `${trim(w.walk_around_lb)} by ${day(w.walk_around_by)}`,
    }) : null,
    ...means(w.points).map((run) => svg("polyline.mean", {
      points: run.map((r) => `${xt(r.t).toFixed(1)},${y(r.lb).toFixed(1)}`).join(" "),
    })),
    ...w.points.map((p) => svg("circle.dot", { cx: x(p.date), cy: y(p.lb), r: 2.2 },
      svg("title", { text: `${day(p.date)} · ${trim(p.lb)} lb · ${p.source}` }),
    )),
  );
}

const weight = {
  id: "fighter-weight",
  title: "weight",
  tab: "fighter",
  slot: "grid",
  span: 4,
  render: off((p) => {
    const w = p.weight;
    const lowest = w.lowest_trained_well_lb;
    return el("div", null,
      el("div.row.gap.weight-line", null,
        w.now_lb != null ? el("span.value", { text: `${trim(w.now_lb)} lb` }) : el("span.faint", { text: "not enough weigh-ins" }),
        w.needs_lb_week != null
          ? el("span.dim", {
              text: `${trim(w.walk_around_lb)} by ${day(w.walk_around_by)} takes `
                + `${Math.abs(w.needs_lb_week).toFixed(2)} lb a week`
                + (w.needs_lb_week < 0 ? " up" : ""),
            })
          : null,
        w.rate_lb_week != null
          ? el(`span.${w.needs_lb_week > 0 && w.rate_lb_week > -w.needs_lb_week ? "bad" : "dim"}`, {
              text: `going ${w.rate_lb_week > 0 ? "+" : ""}${w.rate_lb_week.toFixed(2)} a week`,
            })
          : null,
        w.walk_around_lb == null ? null : from(w.walk_around_source),
      ),
      weightChart(w, api.today()),
      el("div.faint", {
        text: [
          w.walk_around_lb != null
            ? `glide target is the class + ${trim(w.walk_around_lb - w.class_lb)} lb`
            : "no class set",
          lowest != null ? `lowest trained well ${trim(lowest)}` : null,
          "bout dates are guesses until announced",
        ].filter(Boolean).join(" · "),
      }),
    );
  }),
};

// --- the hexes -------------------------------------------------------------------

const CX = 150, CY = 118, R = 80;

function point(i, n, frac) {
  const a = -Math.PI / 2 + (i * 2 * Math.PI) / n;
  return [CX + Math.cos(a) * R * frac, CY + Math.sin(a) * R * frac];
}

/**
 * One hex. A spoke with no input is dashed and carries its absence in words —
 * never drawn as a zero, which is the opposite fact.
 */
function hex({ axes }, { max = 100, unit = "", rings = [50, 100], ringText = null, tone = "cap", why = null }) {
  const n = axes.length;
  const scored = axes.map((a, i) => (a.value == null ? null : point(i, n, Math.min(a.value, max) / max)));
  const shape = scored.filter(Boolean);

  return svg("svg.hex", { viewBox: "0 0 300 250", role: "img" },
    ...rings.map((v) =>
      svg("polygon.ring", { points: axes.map((_, i) => point(i, n, v / max).join(",")).join(" ") }),
    ),
    ...rings.map((v) =>
      svg("text.axis", { x: CX + 3, y: CY - (R * v) / max + 10, text: ringText ? (ringText[v] ?? "") : `${v}${unit}` }),
    ),
    ...axes.map((a, i) => {
      const [ox, oy] = point(i, n, 1);
      const [lx, ly0] = point(i, n, 1.24);
      const ly = ly0 < CY - R ? ly0 - 8 : ly0;
      const anchor = Math.abs(lx - CX) < 8 ? "middle" : lx > CX ? "start" : "end";
      const stat = why?.(a.id);
      const label = svg(`text.hex-label${a.value == null ? ".hex-missing" : ""}${stat ? ".hex-why" : ""}`, {
        x: lx, y: ly, "text-anchor": anchor, text: a.label.toLowerCase(),
        ...(stat ? { tabindex: 0, role: "button", "aria-label": `why ${a.label}` } : {}),
        onclick: stat ? () => (stat.open ?? explain)(stat) : null,
        onkeydown: stat ? (e) => { if (e.key === "Enter") (stat.open ?? explain)(stat); } : null,
      });
      return svg("g", null,
        svg(`line.spoke${a.value == null ? ".spoke-missing" : ""}`, { x1: CX, y1: CY, x2: ox, y2: oy }),
        label,
        svg("text.axis", {
          x: lx, y: ly + 12, "text-anchor": anchor,
          text: a.value == null ? (a.absent ?? "no input") : `${Math.round(a.value)}${unit}`,
        }),
      );
    }),
    shape.length >= 3
      ? svg(`polygon.shape.shape-${tone}`, { points: shape.map((pt) => pt.join(",")).join(" ") })
      : null,
    ...scored.map((pt, i) => pt && svg(`circle.vertex.shape-${tone}`, { cx: pt[0], cy: pt[1], r: 3.5 },
      svg("title", { text: `${axes[i].label}: ${Math.round(axes[i].value)}${unit}${axes[i].reading ? ` · ${axes[i].reading}` : ""}` }),
    )),
  );
}

/** The one explanation on the tab, and only when asked: a stat's "why". */
function explain(stat) {
  openModal(stat.name.toLowerCase(), (body) => {
    const rows = [
      ["question", stat.question], ["why", stat.why], ["free", stat.free],
      ["tested by", stat.tested_by], ["old school", stat.old_school], ["moves with", stat.moves_with],
    ].filter(([, text]) => text);
    body.append(el("dl.why", null, ...rows.flatMap(([k, text]) => [el("dt", { text: k }), el("dd", { text })])));
  });
}

function figure(title, stamp, drawn, note, extra = null) {
  return el("figure.hex-figure", null,
    el("div.row.spread", null, el("span.hex-title", { text: title }), stamp),
    drawn,
    note ? el("figcaption.faint", { text: note }) : null,
    extra,
  );
}

const kcal = (n) => Math.round(n).toLocaleString("en-US");
const signed = (n) => `${n > 0 ? "+" : n < 0 ? "−" : ""}${trim(Math.abs(n))}`;

/**
 * This week's fuel target, under the fuel hex: the numbers to eat to, set on
 * the Sunday. Pressing it (or energy, protein or carbs on the hex) opens the
 * working — the one other place this tab explains itself, and only when asked.
 */
function fuelTarget(plan) {
  if (!plan) return null;
  const open = () => fuelWorking(plan);
  const text = plan.target_kcal == null
    ? `no target this week · ${plan.absent}`
    : `week of ${day(plan.week_of)} · ${kcal(plan.target_kcal)} kcal · `
      + `protein ${plan.protein_g ?? "–"} · carbs ${plan.carbs_g ?? "–"} · fat ${plan.fat_g ?? "–"} g`;
  return el("button.fuel-target", { type: "button", text, onclick: open, title: "the working" });
}

function fuelWorking(plan) {
  const share = Math.round(plan.fat_share * 100);
  const rows = [
    ["week of", `${day(plan.week_of)} · set on Sundays, held to Saturday`],
    ["window", `${day(plan.window_start)} – ${day(plan.window_end)}`],
    plan.intake_kcal != null && ["eaten", `${kcal(plan.intake_kcal)} kcal a day, over ${plan.intake_days} logged days`],
    plan.weight_lb_week != null && ["scale", `${signed(plan.weight_lb_week)} lb a week over ${plan.weighings} weigh-ins`
      + ` = ${signed(plan.weight_lb_week * 500)} kcal a day stored`],
    plan.maintenance_kcal != null && ["maintenance", `${kcal(plan.maintenance_kcal)} kcal a day = eaten − stored`
      + (plan.watch_kcal != null ? ` · the watch says ${kcal(plan.watch_kcal)}` : "")],
    plan.pace_lb_week != null
      ? ["pace", `${trim(plan.now_lb)} → ${trim(plan.walk_around_lb)} lb by ${day(plan.walk_around_by)}: `
        + `${trim(plan.pace_lb_week)} lb a week = ${kcal(plan.deficit_kcal)} kcal a day under`
        + (plan.capped ? " (capped)" : "")]
      : ["pace", "no walk-around ahead: eating to maintenance"],
    plan.target_kcal != null && ["target", `${kcal(plan.target_kcal)} kcal a day`],
    plan.carbs_g != null && ["grams", `${plan.protein_g} protein · ${plan.carbs_g} carbs · ${plan.fat_g} fat`
      + ` — fat is ${share}% of the grams, carbs are the rest`],
    plan.absent && ["missing", plan.absent],
  ].filter(Boolean);
  openModal("fuel target", (body) => {
    body.append(el("dl.why", null, ...rows.flatMap(([k, text]) => [el("dt", { text: k }), el("dd", { text })])));
  });
}

/** The fuel spokes whose numbers come out of the week's target. */
const PLANNED = new Set(["energy", "protein", "carbs"]);

const stats = {
  id: "fighter-stats",
  title: "stats",
  tab: "fighter",
  slot: "grid",
  span: 6,
  render: off((p) => {
    const byId = Object.fromEntries(p.stats.map((s) => [s.id, s]));
    const why = (id) => byId[id] ?? null;
    const inv = p.investment;
    const top = Math.max(0, ...inv.axes.map((a) => a.value ?? 0));
    const max = Math.max(40, Math.ceil(top / 20) * 20);
    const rings = [];
    for (let v = 20; v <= max; v += 20) rings.push(v);
    return el("div.hexes", null,
      // Each spoke against his own first result, which scores 50: the inner
      // ring is "where you started", and a spoke outside it is better.
      figure("capacity", from("tests"), hex(p.capacity, { why, ringText: { 50: "first" } }), p.capacity.note),
      figure("investment", from("logs"), hex(inv, { max, unit: "%", rings, tone: "inv", why }), inv.note),
      figure("fuel", from("logs"),
        hex(p.fuel, { tone: "fuel", why: (id) => (p.fuel_plan && PLANNED.has(id) ? { open: () => fuelWorking(p.fuel_plan) } : null) }),
        p.fuel.note, fuelTarget(p.fuel_plan)),
    );
  }),
};

// --- the body ----------------------------------------------------------------------

/**
 * Where a region sits on the front view, by its key in athlete.toml. The
 * figure's right is the viewer's left. A plural key is both sides; `_left`
 * and `_right` are one. A key with no place here still has its table row.
 */
const PLACES = {
  neck: { c: [200, 70] },
  shoulder: { r: [160, 92], l: [240, 92] },
  upper_back: { c: [200, 112], rear: true },
  low_back: { c: [200, 180], rear: true },
  elbow: { r: [136, 158], l: [264, 158] },
  wrist: { r: [124, 226], l: [276, 226] },
  hand: { r: [121, 248], l: [279, 248] },
  hip: { r: [180, 212], l: [220, 212] },
  hamstring: { r: [178, 272], l: [222, 272], rear: true },
  knee: { r: [175, 322], l: [225, 322] },
  ankle: { r: [172, 400], l: [228, 400] },
  foot: { r: [163, 424], l: [237, 424] },
};

const SINGULAR = { shoulders: "shoulder", elbows: "elbow", wrists: "wrist", hands: "hand",
  hips: "hip", hamstrings: "hamstring", knees: "knee", ankles: "ankle", feet: "foot" };

function places(key) {
  const side = key.match(/^(.*)_(left|right)$/);
  const part = side ? side[1] : (SINGULAR[key] ?? key);
  const spot = PLACES[part];
  if (!spot) return [];
  const rear = Boolean(spot.rear);
  if (spot.c) return [{ at: spot.c, rear }];
  if (side) return [{ at: spot[side[2] === "left" ? "l" : "r"], rear }];
  return [{ at: spot.r, rear }, { at: spot.l, rear }];
}

const nice = (key) => key.replace(/_(left|right)$/, (_, s) => ` ${s[0]}`).replace(/_/g, " ");

/** ≤6 bad, 7-8 the middle step, 9-10 fine; a gated region wears the gate. */
function band(region) {
  if (region.gate) return "gate";
  if (region.health == null) return "none";
  return region.health <= 6 ? "bad" : region.health <= 8 ? "mid" : "ok";
}

function bodyMap(regions) {
  const figure = [
    svg("circle.body", { cx: 200, cy: 40, r: 20 }),
    svg("rect.body", { x: 192, y: 58, width: 16, height: 18 }),
    svg("rect.body", { x: 158, y: 76, width: 84, height: 124, rx: 18 }),
    svg("rect.body", { x: 164, y: 192, width: 72, height: 38, rx: 12 }),
    ...[[164, 90, 136, 158, 124, 226], [236, 90, 264, 158, 276, 226]].map((a) =>
      svg("polyline.limb", { points: `${a[0]},${a[1]} ${a[2]},${a[3]} ${a[4]},${a[5]}`, "stroke-width": 16 })),
    ...[[181, 224, 175, 322, 172, 400], [219, 224, 225, 322, 228, 400]].map((a) =>
      svg("polyline.limb", { points: `${a[0]},${a[1]} ${a[2]},${a[3]} ${a[4]},${a[5]}`, "stroke-width": 22 })),
  ];

  // One label per region. A one-sided region is labelled on its side and a
  // centred one on the right; a paired one goes to whichever column is
  // shorter, from that side's spot. Each column is then stacked top to bottom
  // in the order the spots sit, so no two leaders cross.
  const placed = regions
    .map((region) => ({ region, spots: places(region.id) }))
    .filter((r) => r.spots.length);
  const columns = { left: [], right: [] };
  for (const r of placed.filter((r) => r.spots.length === 1)) {
    columns[r.spots[0].at[0] < 200 ? "left" : "right"].push({ ...r, anchor: r.spots[0].at });
  }
  for (const r of placed.filter((r) => r.spots.length === 2).sort((a, b) => a.spots[0].at[1] - b.spots[0].at[1])) {
    const side = columns.left.length <= columns.right.length ? "left" : "right";
    columns[side].push({ ...r, anchor: r.spots[side === "left" ? 0 : 1].at });
  }

  const marks = [];
  for (const [side, entries] of Object.entries(columns)) {
    const left = side === "left";
    const lx = left ? 90 : 310;
    let last = -Infinity;
    for (const { region, anchor: [fx, fy] } of entries.sort((a, b) => a.anchor[1] - b.anchor[1])) {
      const ly = Math.max(fy, last + 24);
      last = ly;
      marks.push(
        svg("polyline.leader", { points: `${fx},${fy} ${left ? lx + 4 : lx - 4},${ly}` }),
        svg("text.body-label", { x: lx, y: ly + 4, "text-anchor": left ? "end" : "start", text: nice(region.id) }),
      );
    }
  }
  for (const { region, spots } of placed) {
    const score = region.gate ?? (region.health != null ? trim(region.health) : "–");
    const tone = band(region);
    for (const { at: [x, y], rear } of spots) {
      marks.push(svg("g", null,
        svg(`circle.mark.mark-${tone}${rear ? ".mark-rear" : ""}`, { cx: x, cy: y, r: 12 }),
        svg(`text.mark-score.mark-${tone}`, { x, y: y + 4, "text-anchor": "middle", text: score }),
        svg("title", { text: `${nice(region.id)} ${score}${rear ? " (rear)" : ""}` }),
      ));
    }
  }
  return svg("svg.bodymap", { viewBox: "0 0 400 450", role: "img",
    "aria-label": "Body map: his own 0 to 10 rating for each region" }, ...figure, ...marks);
}

function gateStrip(constraint) {
  return el("div.gates", null,
    ...constraint.gates.map((g) =>
      el(`div.gate${g.passed ? ".gate-passed" : g.next ? ".gate-next" : ""}`, null,
        el("span.value", { text: String(g.n) }), ` ${g.unlocks}`,
      ),
    ),
  );
}

const body = {
  id: "fighter-body",
  title: "body",
  tab: "fighter",
  slot: "grid",
  span: 6,
  render: off((p) => {
    const rated = p.regions.filter((r) => r.health != null).sort((a, b) => a.health - b.health);
    const quiet = rated.filter((r) => r.health >= 10 && !r.history.length && !r.trigger && !r.now && !r.watch);
    const shown = rated.filter((r) => !quiet.includes(r));
    return el("div.bodywrap", null,
      p.flags.length
        ? el("div.body-flags", null,
            ...p.flags.map((f) => el("div.verdict-line.bad", { text: `${f.text} · test day ${day(f.date)}` })))
        : null,
      el("div.bodymap-box", null,
        bodyMap(p.regions),
        el("div.faint", {
          text: "his ratings, 0-10 · ringed = rear · front view, his right on the left"
            + (p.regions.some((r) => r.source === "typed") ? " · dated = re-rated on test day" : ""),
        }),
      ),
      el("div.body-side", null,
        ...p.constraints.map((c) => el("div.constraint", null,
          el("div.row.spread", null,
            el("span.value", { text: `${nice(c.region)} · gate ${c.gate_passed} of ${c.gates.length}` }),
            el("span.faint", { text: `${c.kind} since ${day(c.since)} · ${c.status}` }),
          ),
          gateStrip(c),
          el("div.small.dim", {
            text: [
              Object.keys(c.pain).length
                ? `pain ${Object.entries(c.pain).map(([k, v]) => `${k.replace(/_/g, " ")} ${trim(v)}`).join(", ")}`
                  + (c.pain_as_of ? ` (${day(c.pain_as_of)})` : "")
                : null,
              c.blocks.length ? `not yet: ${c.blocks.join(", ")}` : null,
            ].filter(Boolean).join(" · "),
          }),
        )),
        el("table.region-table", null,
          el("thead", null, el("tr", null, ...["region", "now", "sets it off", "fixes it"].map((h) => el("th", { text: h })))),
          el("tbody", null,
            ...shown.map((r) => el("tr", null,
              el("td", { text: nice(r.id) }),
              el(`td.value.tone-${band(r)}`, null,
                trim(r.health),
                r.source === "typed" ? el("span.faint.small", { text: ` ${day(r.rated)}` }) : null,
              ),
              el("td.small", { text: r.trigger || r.watch || r.now || r.history[0] || "" }),
              el("td.small.dim", { text: r.fix || "" }),
            )),
          ),
        ),
        quiet.length
          ? el("div.faint", { text: `10, no history: ${quiet.map((r) => nice(r.id)).join(", ")}` })
          : null,
      ),
    );
  }),
};

// --- how he trains ---------------------------------------------------------------

function quota(label, value, sub) {
  return el("div.quota", null,
    el("span.quota-label", { text: label }),
    el("span.value", { text: value }),
    sub ? el("span.small.dim", { text: sub }) : null,
  );
}

const train = {
  id: "fighter-train",
  title: "how you train",
  tab: "fighter",
  slot: "grid",
  span: 6,
  render: off((p) => {
    const t = p.training;
    const r = t.rounds_now;
    const mc = t.mitts_circuit;
    // Three columns across the page: the week's quotas, what goes into it,
    // and what he is after. A strip rather than a column, so the facts read
    // across in one look instead of as a list to scroll.
    return el("div.train", null,
      el("div.train-col", null,
        el("div.quotas", null,
          quota("lift", `${t.lift_days} a week`, t.lift_days_max > t.lift_days ? `up to ${t.lift_days_max} full-body once sparring` : null),
          quota("am", `${t.am_sessions} a week`, null),
          quota("spar", `≤ ${t.spar_max} a week`, t.spar_rule),
        ),
        t.practice ? el("div.small", null, el("span.faint", { text: "practice " }), t.practice) : null,
      ),
      el("div.train-col", null,
        el("div.small", null,
          el("div.faint", { text: `lifts · ${t.lifts.sets} sets` }),
          el("div", { text: `lower: ${t.lifts.lower.join(", ")}` }),
          el("div", { text: `upper: ${t.lifts.upper.join(", ")}` }),
          t.lifts.variations.length ? el("div.dim", { text: `also ${t.lifts.variations.join(", ")}` }) : null,
        ),
        el("div.small", null,
          el("div.faint", { text: "rounds a week now" }),
          el("span", { text: `shadow ${r.shadow} · bag ${r.bag} · mitts ${r.mitts}` }),
          r.partner_drill_hours ? el("span.dim", { text: ` · drills ${r.partner_drill_hours} h` }) : null,
        ),
        mc ? el("div.small.dim", {
          text: `mitts circuit: ${mc.people} people, ${mc.rounds} × ${clock(mc.round_s)} / ${clock(mc.rest_s)}`,
        }) : null,
        t.records ? el("div.small.dim", { text: `recorded: ${t.records}` }) : null,
        t.plan_followed === false ? el("div.faint", { text: "the calendar plan is not followed" }) : null,
      ),
      p.goals.ranked.length
        ? el("div.train-col", null,
            el("div.faint", { text: "goals, in order" }),
            el("ol.goals.small", null, ...p.goals.ranked.map((g) => el("li", { text: g }))),
          )
        : null,
    );
  }),
};

export default [hero, card, weight, stats, body, train];
