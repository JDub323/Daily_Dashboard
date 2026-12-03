"""Headlines and quotes: the two panels fed straight from `Feeds`."""

from __future__ import annotations

import datetime as dt

from fastapi import APIRouter

from .. import feeds, logs
from ..deps import Cfg, Fetch, Repo, Today
from ..models import api

log = logs.get(__name__)


router = APIRouter()

# -- feeds -------------------------------------------------------------


@router.get("/api/news")
def news(cfg: Cfg, repo: Repo, fetch: Fetch, date: Today) -> api.NewsResponse:
    """Headlines you have not already been shown.

    Dated because the seen-window is measured in days and only the
    browser knows which day it is -- the same rule every other dated
    endpoint follows.

    Order matters: filter, *then* quota. Slicing to two politics
    headlines first and dropping the read ones second leaves one.
    """
    window = cfg.news.repeat_window_days
    # `before=date`: today's own picks are excluded from today's filter.
    # Showing a headline records it, so without that bound the second
    # request of the day filters out what the first just displayed and a
    # refresh swaps every story out from under you.
    seen = repo.seen_links(date - dt.timedelta(days=window), date) if window else set()
    got = fetch.news()
    candidates = got.value
    picks = feeds.apply_quotas([i for i in candidates if i.key not in seen], cfg.news.quotas)

    if not picks:
        # Every candidate is one you have seen. That means the feeds have
        # gone stale, not that you have read the internet, and an empty
        # panel would read as a fetch failure. Show the normal selection.
        log.info("every news candidate was already seen; showing them anyway")
        picks = feeds.apply_quotas(candidates, cfg.news.quotas)

    repo.record_seen([i.key for i in picks], date)
    if window:
        repo.prune_seen(date - dt.timedelta(days=window))
    return api.NewsResponse(items=picks, feed=feeds.feed_meta(got))


@router.get("/api/markets")
def markets(fetch: Fetch) -> api.MarketsResponse:
    got = fetch.markets()
    return api.MarketsResponse(rows=got.value, feed=feeds.feed_meta(got))
