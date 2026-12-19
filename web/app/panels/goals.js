// The home tab's goals board: results, not habits.
//
// It took the year-so-far heatmap's place beside what is owed (2026-12-19).
// The heatmap answered "did I keep it up", which the statusline's ring already
// says every day; this answers "is any of it adding up to something", which
// nothing else on the dashboard did.
//
// One row per goal — title, where it is, and its state — and a click opens
// the row in place to tick a step, type a number or choose an option. The
// state is the server's (see dashboard/goals.py): the point of the board is
// the forcing rule, a vague goal drawn in the alarm colour with what it needs,
// and that rule lives in one place.
//
// The goals themselves are goals.toml, edited by hand. Nothing here writes
// the file; every write here is a row in `goal_progress`.

import * as api from "../api.js";
import { el } from "../dom.js";
import { figure, numberFormatter, shortDate, sourceNote, stateClass, stateLabel, tally } from "../goals.js";
import { rerender } from "../panel.js";
import { put, store } from "../store.js";
import { toast } from "../ui.js";

/** Rows held open across redraws, by goal id. A write redraws the panel, and
 *  a row that snapped shut under the checkbox you just ticked would be a
 *  board that fights you. */
const open = new Set();

async function send(path, body) {
  try {
    put("goals", await api.post(path, body));
  } catch (error) {
    toast(`goal not saved: ${error.message}`);
  }
}

function numberBody(goal) {
  const fmt = numberFormatter(goal);
  const facts = [
    goal.start != null ? `start ${fmt(goal.start)}` : null,
    goal.target != null ? `target ${fmt(goal.target)}` : null,
    goal.expected != null ? `on the line today: ${fmt(goal.expected)}` : null,
  ].filter(Boolean);
  const parts = [
    el("div.faint.small", { text: [sourceNote(goal), ...facts].join(" · ") }),
  ];
  if (goal.source === "manual") {
    const input = el("input.goal-input", {
      type: "number",
      step: "any",
      value: goal.current ?? "",
      placeholder: "now",
      "aria-label": `current value for ${goal.title}`,
    });
    const set = () => {
      const value = Number(input.value);
      if (input.value === "" || !Number.isFinite(value)) return;
      send("/api/goals/value", { goal_id: goal.id, value });
    };
    input.addEventListener("keydown", (event) => {
      if (event.key === "Enter") set();
    });
    parts.push(el("div.row", null, input, el("button", { text: "set", onclick: set })));
  }
  return parts;
}

function stepsBody(goal) {
  return [
    el("div.faint.small", { text: goal.done_when ? `done when: ${goal.done_when}` : "done when: ?" }),
    ...goal.steps.map((step) =>
      el("label.goal-step", null,
        el("input", {
          type: "checkbox",
          checked: step.done,
          onchange: (event) =>
            send("/api/goals/step", { goal_id: goal.id, step: step.text, done: event.target.checked }),
        }),
        el(`span${step.done ? ".faint" : ""}`, { text: step.text }),
        step.by ? el("span.faint.small", { text: shortDate(step.by) }) : null,
      ),
    ),
  ];
}

function decisionBody(goal) {
  return [
    goal.question ? el("div", { text: goal.question }) : null,
    el("div.faint.small", {
      text: goal.criteria.length ? `criteria: ${goal.criteria.join(" · ")}` : "criteria: none yet",
    }),
    el("div.row.goal-options", null,
      ...goal.options.map((option) =>
        el(`button${option === goal.choice ? ".goal-chosen" : ""}`, {
          text: option,
          title: option === goal.choice ? "chosen — click to take it back" : "choose this",
          onclick: () =>
            send("/api/goals/choice", { goal_id: goal.id, option: option === goal.choice ? "" : option }),
        }),
      ),
    ),
  ];
}

function detail(goal) {
  const body = goal.kind === "number" ? numberBody(goal)
    : goal.kind === "steps" ? stepsBody(goal)
      : decisionBody(goal);
  return el("div.goal-detail", null,
    ...body,
    el("div.row", null,
      el("button.tiny", {
        text: goal.marked_done ? "not done" : "mark done",
        onclick: () => send("/api/goals/done", { goal_id: goal.id, done: !goal.marked_done }),
      }),
    ),
  );
}

function row(goal) {
  const isOpen = open.has(goal.id);
  return el(`div.goal${isOpen ? ".open" : ""}`, null,
    el("button.goal-row", {
      "aria-expanded": isOpen ? "true" : "false",
      onclick: () => {
        if (isOpen) open.delete(goal.id);
        else open.add(goal.id);
        rerender("goals");
      },
    },
      el("span.goal-title", { text: goal.title }),
      el("span.goal-figure.faint", { text: figure(goal) }),
      el(`span.goal-state.${stateClass(goal)}${goal.state === "unclear" ? ".goal-needs" : ""}`, {
        text: stateLabel(goal),
      }),
    ),
    isOpen ? detail(goal) : null,
  );
}

/** `llm spend (est.) · today $0.00 · 7d $0.04 · 30d $0.31` — kept from the
 *  heatmap card it replaced, quietly, as the board's last line. */
function usd(amount) {
  if (!amount) return "$0.00";
  return amount < 0.01 ? "<$0.01" : `$${amount.toFixed(2)}`;
}

async function spendLine(node) {
  try {
    const spend = await api.get("/api/spend", { date: api.today() });
    node.textContent = ["llm spend (est.)", ...spend.windows.map((w) => `${w.label} ${usd(w.usd)}`)]
      .join(" · ");
  } catch {
    // Swallowed: a cost estimate that cannot be read is not a reason to
    // swap the whole board for the harness's retry button.
    node.textContent = "llm spend — unavailable";
  }
}

export default {
  id: "goals",
  title: "✦ goals",
  tab: "home",
  // Half the hero row, beside what is owed — the slot the heatmap had.
  slot: "hero",
  hero: true,
  span: 3,

  async render(node) {
    const board = store.state.goals ?? {};
    const spend = el("div.goal-spend.faint.small", { text: "llm spend — reading…" });
    let body;
    if (board.error) {
      body = [el("div.err", { text: `${board.file} does not load: ${board.error}` })];
    } else if (!board.season) {
      body = [el("div.faint", { text: board.note ?? "no goals" })];
    } else {
      const { season, goals } = board;
      const counts = tally(goals);
      body = [
        el("div.row.spread.goal-season", null,
          el("span.faint.small", {
            text: `${season.name} · ${shortDate(season.starts)} – ${shortDate(season.ends)}`,
          }),
          counts ? el("span.faint.small", { text: counts }) : null,
        ),
        goals.length
          ? el("div.goal-list", null, ...goals.map(row))
          : el("div.faint", { text: `no goals in this season — add some to ${board.file}` }),
      ];
    }
    node.replaceChildren(...body, spend);
    await spendLine(spend);
  },
};
