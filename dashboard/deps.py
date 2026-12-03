"""What a route can ask FastAPI to hand it: the settings, a repository on the
process's one connection, the feed cache, and the browser's own date.
"""

from __future__ import annotations

import datetime as dt
from typing import Annotated, Literal

from fastapi import Depends, Query, Request

from .config import Settings
from .db import Repository
from .feeds import Feeds


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_repo(request: Request) -> Repository:
    return Repository(request.app.state.db.conn)


def get_feeds(request: Request) -> Feeds:
    return request.app.state.feeds


Cfg = Annotated[Settings, Depends(get_settings)]
Repo = Annotated[Repository, Depends(get_repo)]
Fetch = Annotated[Feeds, Depends(get_feeds)]

# The browser supplies its own local date on every dated request. On GETs it
# is a query parameter for the same reason it is a body field on POSTs.
Today = Annotated[dt.date, Query(description="the browser's local date")]

# Which kind of look at the health panel this is, and so how stale a set of
# watch readings the caller will put up with. Absent means "just read the
# table" -- which is what the phone wants, since it is on a tailnet asking a
# laptop to do something the laptop is better placed to decide the timing of.
#
# `beat` is the pulse's unattended thirty-second poll and `focus` is the pulse
# after you turned back to the window; the two floors they map to live in
# `[garmin]`. Nothing here forces a sync: both are floors, and `_claim` is
# still the only thing that decides whether a trip actually happens.
Beat = Annotated[
    Literal["beat", "focus"] | None,
    Query(description="the pulse's reason for asking, which picks the sync floor"),
]
