"""The HTTP routes, one router per part of the dashboard.

Every handler is thin on purpose: validate (FastAPI does it from the models),
call one function in `content`/`feeds`/`state`, return a model. The business
logic lives in modules that can be called without a socket.

Handlers are sync `def`, so FastAPI runs them on the threadpool. That is
deliberate -- everything underneath (urllib, sqlite3, subprocess) blocks, and
pretending otherwise on an async handler would stall the event loop.

No two routers share a path, so the order here decides nothing. What does
need an order -- the `/api/*` 404 and the static mount, both last -- is in
`server._register`.
"""

from . import (
    agenda,
    games,
    investigate,
    maths,
    news,
    papers,
    portfolio,
    quicklogs,
    system,
    theorems,
    training,
)

ROUTERS = (
    system.router,
    news.router,
    portfolio.router,
    agenda.router,
    maths.router,
    investigate.router,
    games.router,
    theorems.router,
    papers.router,
    training.router,
    quicklogs.router,
)
