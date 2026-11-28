"""The post-practice page: the notebook half of the session tab.

Asked for 2026-11-27. Practice opens with a HIIT block he wears the watch for,
and the rest is technique work -- full-court drills, light touch sparring,
partner drills -- at an intensity not worth logging as load. So the page logs
one session, the HIIT, and keeps the rest as words:

- **The HIIT.** Which of five it was (`full`, `upper`, `lower`, `core`,
  `cardio`) and his RPE. Length, start and heart rate come off the watch's
  `hiit` activity, which the sync pushes about the moment it sees it. With
  no activity -- the watch was left in the bag -- the minutes are typed.
- **The notes.** What he learned, and what needs work.
- **Sparred.** A yes opens the spar card on the phone; the spar itself is
  logged as its own session, as it always was.

One page per day, and saving again replaces it. That is also what makes a
resend from the phone's queue harmless: the same body lands on the same page
and re-answers the same session rather than adding one.
"""

from __future__ import annotations

from typing import Any

from .models import api
from .models import domain as d
from .models.common import SessionKind


def write(repo: Any, body: api.PracticeRequest) -> d.PracticeNote:
    prior = repo.practice_note(body.date)
    session_id = prior.session_id if prior else None

    if body.hiit is not None:
        assert body.rpe is not None  # the request's own validator
        kind = SessionKind.conditioning
        focus = f"cardio.hiit.{body.hiit}"
        if body.activity_id is not None:
            activity = repo.activity(body.activity_id)
            if activity is None:
                raise LookupError(f"no activity {body.activity_id}")
            claimed = repo.session_of_activity(activity.id)
            if claimed is not None:
                repo.answer_session(claimed.id, kind, focus, body.rpe)
                watch_id = claimed.id
            else:
                watch_id = repo.claim_activity(activity, kind, focus=focus, rpe=body.rpe).id
            # A HIIT typed by hand on this page before the watch's arrived is
            # the same twenty minutes: the watch's replaces it, never adds.
            if session_id is not None and session_id != watch_id:
                typed = repo.session(session_id)
                if typed is not None and typed.garmin_activity_id is None:
                    repo.delete_session(typed.id)
            session_id = watch_id
        else:
            existing = repo.session(session_id) if session_id is not None else None
            if existing is not None:
                repo.answer_session(existing.id, kind, focus, body.rpe, minutes=body.minutes)
            elif body.minutes is None:
                raise ValueError("no HIIT from the watch -- how many minutes was it?")
            else:
                session_id = repo.add_session(
                    body.date, kind, body.rpe, body.minutes, focus=focus
                ).id

    return repo.put_practice_note(
        d.PracticeNote(
            date=body.date,
            session_id=session_id,
            learned=body.learned.strip(),
            work_on=body.work_on.strip(),
            sparred=body.sparred,
        )
    )
