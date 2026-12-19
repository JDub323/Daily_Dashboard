"""Quotes: the panel fed straight from `Feeds`."""

from __future__ import annotations

from fastapi import APIRouter

from .. import feeds
from ..deps import Fetch
from ..models import api

router = APIRouter()


@router.get("/api/markets")
def markets(fetch: Fetch) -> api.MarketsResponse:
    got = fetch.markets()
    return api.MarketsResponse(rows=got.value, feed=feeds.feed_meta(got))
