# Winter break: what changes in the dashboard (Dec 21 – Jan 10)

**Status (2026-12-20): approved 2026-12-18 and built 2026-12-19** (prune, fix,
quotas, goals; commits 5b234b3 to b025ee5). What it deferred is in
[TODO.md](TODO.md). The demo, `web/_break-mock.html`, was deleted on 2026-12-20
once the real thing shipped; it is in git at 13485e5. It had four views: home
over break, how the calendar fills, what gets cut, and the phone.

**Verdict.** Don't pause the dashboard. Retarget it for three weeks instead:
fill the calendar from the box, cut or park the features you won't use, and put
one break board where the year heatmap is. Most of the data already comes in:
Garmin sleep and runs, the scale, `lift_log`, sessions, and the check-in's
bed/wake clocks.

Your Google Calendar holds nothing from Dec 19 to Jan 11 except four holidays.
So the "out of place" part is everything built around the semester.

## 1. Filling the calendar (your main concern)

Three kinds of goal, three ways in. All of them go through the box, and typing
them in works today.

- **First:** make one Google calendar called **Break**. Everything break-shaped
  goes there, so on Jan 10 you hide or delete one calendar instead of deleting
  events one by one. The box already sends a line to any calendar named in
  quotes (`"Break" …`).
- **Anchors** (same time every day: the fight at breakfast, room, coding and job
  blocks): paste these once with ctrl+enter, using `every mon … until jan 10`.
  The box only repeats weekly, so a daily anchor takes seven lines. *Small
  build:* teach the box `every day`.
- **Quotas** (lift ×3, run ×3, Lean 3 h, math about 2 h, mitts when Dad's up):
  the days move, so you place them each Sunday night (`\gym lift mon
  10am-11:30am`). *Build:* a strip over the week grid that counts done / target
  and how many are on the calendar, and shows red when one is short.
- **Deadlines and todos:** `\event training block due mon` is the Monday
  deadline you asked for. `todo …` lines with no date only go on the due list.
  Both work today, so there's no need for the `brk` subject idea from the first
  draft.
- **Not on the calendar:** bed and wake become lines on the grid, technique hour
  adds up from your logged sessions, and sleep comes from Garmin.
- *Later:* the Sunday fight pick writes each day's fight into its 7:45 event.

## 2. Cutting features

The demo's cuts page lists 25 features as keep / park / cut, preset to my
suggestion, and produces a text summary to paste back. *Park* hides a feature
and stops its gathering, keeps the code, and brings it back with one config
line. *Cut* deletes it from the code.

- **Keep:** the week grid, due list, health, fighter, math problem, weekly math
  batch, theorem deck, piano, day log, feel pings.
- **Park:** year heatmap, trick of the day, theorem recall, argument patterns,
  headlines, word, chess, arXiv paper, markets (both), practice cards,
  dining-hall menu.
- **Cut:** the policy class's daily investigation (the class is over), the
  spelling bee, the wordle and pokedoku links.

That leaves five tabs (home, health, math, dailies, fighter) instead of seven.

## 3. Close what assumes campus (config only)

- **Practice.** End the open practice and fun-run rows in `training.toml` on
  Dec 20. Reopen them in spring. Don't use the camp pause: it shifts the
  program's weeks.
- **Dining.** Turn off the dining-hall menu.
- **Classes.** Clear the fall classes from `[todo.subjects]`; spring classes
  go in on Jan 10.
- **Meal reminders.** Retime `[[feel.meals]]` to when you eat at home.
- **Schedule.** Change `athlete.toml [schedule]` to Lifetime's hours.

## 4. The day, for three weeks (tentative)

- **Required:** check-in · 3 meals · in bed by 23:00 (Dec 31 exempt) · up by
  7:30 · 60 min of technique · one room thing · today's fight.
- **Math:** you want about 2 h a week, so the math problem comes off the
  required list and is worth points instead.
- **Reverting:** the change goes behind a dated window in `web/app/day.js`, so
  it switches back by itself.

## 5. Training block: yours

You're writing it yourself, and it's due Monday Dec 21 (see the deadline line
above). The dashboard only displays it. The lift targets (365 / 365 / 205 / 135)
only show progress if you type the weight for those four lifts; `lift_log`
already has the field.

## 6. Board, phone log, fight pick

- **Board.** It goes where the year heatmap is.
  - A 21-day grid of the required items, plus sleep average.
  - Progress lines for weight (181.0 sits on the fuel target's existing line),
    5k, mileage, and the four lifts.
  - Checkboxes for the one-off results.
  - No Mario Kart.
- **Phone.** One new `day` button: the fight tick plus a one-line takeaway, the
  room tick, Lean minutes, and coding minutes per project. Coding minutes
  answer "how much time can I give side projects next semester".
- **Fight pick.** A Sunday scheduled task picks 7 fights, each with 3 things to
  watch and a lesson. It runs on your Claude plan, about 20 web searches a week.

## Still open

- Your keep / park / cut choices (paste them from the demo).
- **Board placement:** home, its own tab, or the fighter tab.
- **Recording feedback:** your own notes, or AI review of stills from the video.
- **Small facts:** home meal times, Lifetime's hours, which Lean game.
- Whether to put the Monday deadline on your calendar now.
