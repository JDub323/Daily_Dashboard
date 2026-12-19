# Dashboard TODO queue

Deferred from the 2026-12-18 redesign plan (prune, fix, quotas, goals). Each
item waits for its trigger. Nothing here is decided in detail.

## Waiting on John

- **Training logging redesign.** Trigger: he has written his training program.
  - Today: `lift_log` has 0 rows ever, round cards were used in one session,
    and watch sessions go unclaimed (3 in the week of Dec 14).
  - He finds logging on the phone annoying, the round clocks most of all.
  - Once the program exists, write cards he fills out and measure adherence
    against it.
- **Claude Duet bridge.** He chose "decide later". Options:
  1. Duet reads Google Calendar through its own connector. Quotas and goal
     deadlines already live there as events, so this needs no code.
  2. A read-only MCP server over Tailscale Funnel with a secret token,
     covering goals, quotas, weight and sleep. This puts an endpoint on the
     public internet.
  3. Duet places the week's quotas itself, around family and class busy time.

  He wants goals to come up in Duet's briefing.
- **Spring classes.** Trigger: Jan 10.
  - Replace the fall `[todo.subjects]`. They were left in over break because
    `tests/test_api.py` reads the real `fpm` / `os` aliases, so those tests
    change in the same commit.
  - The spring classes are already on the Classes calendar, imported
    2026-12-19 from his registrar ICS, MW/TTh weekly from Jan 11 to Apr 28:
    - CSE 40567 Computer Security (MW 2:00)
    - MUS 10090 Music Fundamentals (MW 9:30)
    - CSE 40625 Machine Learning (TTh 9:30)
    - CSE 40175 Ethical and Professional Issues (TTh 11:00)
    - MATH 40530 Elliptic Curves and Cryptography (TTh 2:00)
    - ACMS 46800 Directed Readings (F 3:30)

    The aliases still need choosing with him.
  - Reopen spring practice with new `[[recurring]]` rows in `training.toml`.
  - Turn `[dining]` back on.
- **Steps from Garmin.** Only if he wants them. Nothing collects `totalSteps`
  today.

## Later builds

- **Revamp word / spelling / chess.** He called them "solid dailies" that need
  rework.
  - Word of the day makes most of the LLM calls and fails about 13% of the
    time.
  - Spelling has been unused since Nov 13, chess since Nov 24.
- **Fight at breakfast.** A Sunday batch picks 7 fights tied to his cards, each
  with 3 things to watch and a lesson. It writes each pick into that morning's
  7:45 calendar event.
- **Phone "day" button.** Room tick, fight tick plus a one-line takeaway, Lean
  minutes, and coding minutes per project. Coding minutes answer "how much time
  can I give side projects next semester".
- **Family calendar.** Done differently (f87a12d): there is no secret iCal address,
  so the break's family events were copied from his screenshots into the
  gitignored `family_calendar.toml` (`dashboard/localcal.py`), drawn on the
  dashboard only. Its events are dated, so the gating is free. Still open: a
  `busy_blocks()` helper for automatic quota placement. Family green and
  "Graham 2b" green look alike in the legend.
- **Technique recording feedback.** Either his own notes, or AI review of
  stills pulled from the video.
- **Theorem recall and deck.** Paused, not deleted. Bring them back when he
  starts learning new theorems again.
