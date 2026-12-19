// The chess panel: a lichess link and three self-report buttons.
//
// The inline board is gone — 1,991 lines of vendored chess.js, a ~130-line
// mount function, the classic-script/ES-module split in index.html, and the
// board CSS with it. The replacement already existed as the PGN-parse-failure
// fallback; it is now the whole feature.
//
// `mistakes` and `hints` left the schema with the board. The puzzle's rating
// did not: it is still the elo opponent.

import * as api from "../api.js";
import { opener } from "../daily.js";
import { el, link, mount } from "../dom.js";
import { put, store } from "../store.js";
import { lastDelta, summaryRow } from "./math.js";

// The "solve it on lichess" anchor of the last render, or null when the panel
// has nothing to open — before the gather, and once the puzzle is reported.
// `onEnter` clicks it rather than opening the URL itself, for the reason
// `takeHint` does: the anchor already carries target and rel, and a click that
// descends from a keypress is a gesture the popup blocker allows.
let solveLink = null;

const OUTCOMES = [
  { outcome: "clean", label: "solved clean", cls: "ok" },
  { outcome: "messy", label: "solved w/ mistakes", cls: "" },
  { outcome: "failed", label: "failed", cls: "bad" },
];

export default {
  id: "chess",
  title: "♞ chess puzzle",
  tab: "dailies",
  slot: "grid",
  // A whole row. It shared one with the piano panel, which is gone, and half a
  // row with nothing beside it reads as a card that failed to load its pair.
  span: 6,
  // Still folds when it is done, even without the hero's padding: the heading
  // plus "1467 +8 · abc12" is the whole story once the puzzle is reported.
  collapsible: true,

  /** Rating and what today's puzzle did to it. See the math panel's. */
  summary() {
    const chess = store.state.chess;
    if (!chess.puzzle_id || chess.status === "open") return `${chess.summary.rating}`;
    const last = chess.summary.history[chess.summary.history.length - 1];
    const delta = last?.delta == null ? "" : ` ${last.delta >= 0 ? "+" : ""}${last.delta}`;
    return `${chess.summary.rating}${delta} · ${chess.puzzle_id}`;
  },

  /**
   * Enter opens the puzzle.
   *
   * The card holds three report buttons, so `nav.enter` descends into them —
   * which is what you want *after* you have solved it and useless before, and
   * the link is the one thing you always do first. Shift-Enter still descends.
   */
  onEnter() {
    if (!solveLink) return false;
    solveLink.click();
    return true;
  },

  async render(node) {
    const chess = store.state.chess;
    const head = summaryRow(chess.summary);

    // Fetched at boot by `daily.js`. The gather is guarded on `puzzle_id`
    // being absent, and has to be: `open_chess_attempt` upserts on the date,
    // so a second fetch would replace a puzzle you are part way through with
    // a different one and keep the rating it was opened against.
    if (!chess.puzzle_id) {
      solveLink = null;
      mount(node, head, opener("chess"));
      return;
    }

    const puzzleLine = el("div.faint", null,
      "puzzle ", link(chess.puzzle_url, chess.puzzle_id),
      " ", el("span.tag", { text: `rated ${chess.puzzle_rating}` }),
      chess.themes.length ? ` · ${chess.themes.slice(0, 4).join(" · ")}` : null,
    );

    if (chess.status !== "open") {
      solveLink = null;
      mount(node, head,
        el("div.ok", null, "done for today ✓ ", lastDelta(chess.summary)),
        puzzleLine,
      );
      return;
    }

    const buttons = OUTCOMES.map(({ outcome, label, cls }) =>
      el(`button${cls ? `.${cls}` : ""}`, {
        text: label,
        onclick: async (e) => {
          [...e.target.parentNode.children].forEach((b) => (b.disabled = true));
          put("chess", await api.post("/api/chess/finish", { outcome }));
          await this.render(node);
        },
      }),
    );

    solveLink = link(chess.puzzle_url, "solve it on lichess ↗", { class: "big" });
    mount(node, head, puzzleLine,
      el("div.row", null, solveLink),
      el("div.faint", { text: "then report how it went:" }),
      el("div.row", null, ...buttons),
    );
  },
};
