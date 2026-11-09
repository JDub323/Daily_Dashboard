// The box's cheat sheet, behind the `?` in the week's header.
//
// A cheat sheet, not a manual: what you type beside what it does, in four
// sections in the order a line is read — where it goes, when, todo, and the
// class aliases. The calendar names and aliases come from the server, so the
// sheet prints what config.toml says rather than what it said when this was
// written.
//
// The backslash that cancels an alias (`\os`) is deliberately not on it: that
// escape was asked to stay off screen.

import * as api from "../api.js";
import { el } from "../dom.js";
import { openModal } from "../ui.js";

/** One section: a heading over `[what you type, what it does]` rows. */
function section(title, rows, note = null) {
  return el("div", null,
    el("div.calhelp-h", { text: title }),
    el("div.calhelp-grid", null,
      ...rows.flatMap(([line, means]) => [
        el("code.calhelp-line", { text: line }),
        typeof means === "string" ? el("span", { text: means }) : means,
      ]),
    ),
    note ? el("div.calhelp-note", { text: note }) : null,
  );
}

/** `→ Homework`, with the calendar name standing out from the arrow. */
const to = (calendar, rest = "") => el("span", null, "→ ", el("b", { text: calendar }), rest);

function sheet(panel) {
  const cal = {
    event: panel?.event_calendar ?? "Special Events",
    classes: panel?.default_calendar ?? "Homework",
    exams: panel?.exam_calendar ?? "Tests",
    gym: panel?.gym_calendar ?? "Training",
  };
  const weeks = panel?.recur_weeks ?? 12;
  const aliases = panel?.aliases ?? [];

  return el("div.calhelp", null,
    section("where it goes — first match wins", [
      ["\\event", to(cal.event, ", whatever else the line says")],
      ['"Calendar"', to("that calendar", " — any of yours, any case")],
      ["\\gym", to(cal.gym)],
      ["class + exam", to(cal.exams, " — exam, test, midterm, final, quiz")],
      ["class", to(cal.classes)],
      ["anything else", to(cal.event)],
    ], "\\event, \\gym and the quotes are removed from the title. exam words stay.",
    ),
    section("when", [
      ["fri 6pm", "an hour long"],
      ["8am-10am · 9:25-10:30", "a range sets the length"],
      ["(no time)", "all day"],
      ["today · tomorrow · fri · 3/14 · mar 14", "the day — every line needs one"],
      ["every tue", `weekly, ${weeks} weeks`],
      ["every other tue", "fortnightly"],
      ["for 3 weeks · until dec 5", "how long a repeat runs"],
    ]),
    section("todo", [
      ["todo fix the table", "no day, no event — only on the list"],
      [`${cal.classes} · ${cal.exams}`, "these get a checkbox on the due list"],
      ["tick", "deletes the calendar event"],
    ]),
    section("classes", aliases.length
      ? aliases.map((a) => [a.key, a.name])
      : [["—", "none set — [todo.subjects] in config.toml"]],
    "an alias or the full name, anywhere in the line, makes it that class.",
    ),
    section("keys", [
      ["enter", "add (one line)"],
      ["ctrl+enter", "add every line"],
      ["esc", "clear the box"],
    ]),
  );
}

export function openCalendarHelp() {
  openModal("the box", (body) => {
    body.replaceChildren(el("div.faint.small", { text: "…" }));
    api
      .get("/api/todo", { date: api.today() })
      .then((panel) => body.replaceChildren(sheet(panel)))
      // Unreachable server: the sheet with the default names is still right.
      .catch(() => body.replaceChildren(sheet(null)));
  });
}
