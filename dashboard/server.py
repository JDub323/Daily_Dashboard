"""The HTTP layer's wiring: the app, its lifespan, how errors map to status
codes, the static files, and the entry point. The routes themselves are in
`dashboard/routes/`, one router per part of the dashboard.

Three deletions worth naming:

* `POST /api/state` is gone. It full-replaced the entire state from whatever
  a browser tab happened to be holding, and was already commented "legacy,
  avoid" while still being live.
* `POST /api/state/merge` is gone with it. One endpoint per write plus
  per-column UPDATE leaves whole-subtree merging nothing to do.
* The hand-written static map is gone. The front end is ES modules now, so
  it is a directory of files rather than three named ones, and `/chess.js`
  simply does not exist any more.
"""

from __future__ import annotations

import logging
import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from contextlib import asynccontextmanager
from typing import Any

import pydantic
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from . import (
    athlete,
    feel,
    garmin,
    investigate,
    logs,
    routes,
    webauthn,
)
from .config import Settings, load_env, settings
from .content import ContentError
from .db import Database
from .feeds import FeedError, Feeds
from .llm import LlmError

log = logs.get(__name__)

VENDOR_PREFIX = "/vendor/"
ONE_YEAR = 60 * 60 * 24 * 365


class StaticAssets(StaticFiles):
    """StaticFiles that says what the browser may cache.

    Starlette sends `ETag` and `Last-Modified` but no `Cache-Control`, so
    browsers fall back to *heuristic* freshness and will serve a stored copy
    without revalidating at all. Editing `app/main.js` and reloading then
    shows the old module -- which is indistinguishable from the edit not
    having worked, and cost an hour of exactly that confusion.

    `no-cache` does not mean "do not store"; it means "revalidate first". The
    ETag turns that into a 304 against a server on loopback.
    """

    def file_response(
        self,
        full_path: os.PathLike[str],
        stat_result: os.stat_result,
        scope: Any,
        status_code: int = 200,
    ) -> Any:
        response = super().file_response(full_path, stat_result, scope, status_code)
        if str(scope.get("path", "")).startswith(VENDOR_PREFIX):
            # Version-pinned and never edited in place, fonts included.
            response.headers["cache-control"] = f"public, max-age={ONE_YEAR}, immutable"
        else:
            response.headers["cache-control"] = "no-cache"
        return response


# --- app wiring ------------------------------------------------------------


@asynccontextmanager
async def lifespan(app: FastAPI):
    cfg: Settings = app.state.settings
    logs.setup(
        cfg.server.log_level, cfg.root / cfg.server.log_file if cfg.server.log_file else None
    )
    load_env(cfg.root / ".env")
    app.state.db = Database(cfg.path("db"))
    app.state.feeds = Feeds(cfg)
    # Read once now so a bad edit to athlete.toml is in the log from boot. It
    # never stops the boot: the profile names the fault, and the fight date
    # falls back to training.toml until it is fixed.
    athlete.check(cfg.path("athlete"))
    # Both stores are per-process and in memory, so a restart re-locks the
    # portfolio. That is the intent, not a limitation: nothing about a
    # five-minute unlock should outlive the process that granted it.
    app.state.rp = webauthn.for_settings(cfg.server.host, cfg.server.port, cfg.portfolio.rp_id)
    app.state.challenges = webauthn.Challenges()
    app.state.unlocks = webauthn.Unlocks(cfg.portfolio.unlock_seconds)
    # The feel pings. The one thread here that runs on the laptop's clock rather
    # than on a request -- see the head of `dashboard/feel.py` for why that is
    # the one place the server may ask what time it is.
    pings = feel.start(cfg, app.state.db) if cfg.feel.pings and not cfg.paused else None
    log.info("dashboard ready on http://%s:%s", cfg.server.host, cfg.server.port)
    if cfg.portfolio.enabled:
        # Logged because the failure it prevents is silent and confusing: at
        # any other origin the browser refuses the ceremony before the server
        # is involved, so the panel's only symptom is a button that does
        # nothing.
        log.info("portfolio unlock requires %s", next(iter(app.state.rp.origins)))
    try:
        yield
    finally:
        if pings is not None:
            pings.set()
        app.state.db.close()


def create_app(cfg: Settings | None = None) -> FastAPI:
    app = FastAPI(title="Daily Dashboard", lifespan=lifespan, docs_url="/api/docs")
    app.state.settings = cfg or settings()
    _register(app)
    return app


# --- error handling --------------------------------------------------------


def _register_errors(app: FastAPI) -> None:
    """Map domain failures onto status codes, and log the traceback.

    The panel still gets a one-line message -- but it is no longer the *only*
    place the failure exists. `logger.exception` keeps the stack.
    """

    @app.exception_handler(FeedError)
    def _feed(request: Request, exc: FeedError) -> JSONResponse:
        log.warning("%s: feed unavailable: %s", request.url.path, exc)
        return JSONResponse({"error": str(exc)}, status_code=503)

    @app.exception_handler(LlmError)
    def _llm(request: Request, exc: LlmError) -> JSONResponse:
        log.exception("%s: LLM call failed", request.url.path)
        return JSONResponse({"error": str(exc)}, status_code=502)

    @app.exception_handler(ContentError)
    def _content(request: Request, exc: ContentError) -> JSONResponse:
        log.exception("%s: unusable generated content", request.url.path)
        return JSONResponse({"error": str(exc)}, status_code=502)

    @app.exception_handler(investigate.InvestigateError)
    def _ballot(request: Request, exc: investigate.InvestigateError) -> JSONResponse:
        # 400, not 502: nothing upstream failed. A ballot that will not parse is
        # a paste that went wrong, and the message says which way -- so it is
        # logged at info without a traceback, like the other client mistakes.
        log.info("%s: unusable ballot: %s", request.url.path, exc)
        return JSONResponse({"error": str(exc)}, status_code=400)

    @app.exception_handler(garmin.GarminError)
    def _garmin(request: Request, exc: garmin.GarminError) -> JSONResponse:
        # 502 and no traceback. Every case is the far end -- an expired token
        # store, a login Garmin declined, an endpoint that changed shape
        # overnight -- and the message already names the command that fixes the
        # one of them that is fixable from here.
        log.warning("%s: garmin unavailable: %s", request.url.path, exc)
        return JSONResponse({"error": str(exc)}, status_code=502)

    @app.exception_handler(webauthn.WebAuthnError)
    def _webauthn(request: Request, exc: webauthn.WebAuthnError) -> JSONResponse:
        # 400 and no traceback. Every case here is either an expired challenge
        # or a ceremony the user abandoned, both of which are ordinary; a real
        # forgery attempt is indistinguishable from them at this layer and
        # would only fill the log with stacks from the retry loop.
        log.info("%s: unlock rejected: %s", request.url.path, exc)
        return JSONResponse({"error": str(exc)}, status_code=400)

    @app.exception_handler(PermissionError)
    def _locked(request: Request, exc: PermissionError) -> JSONResponse:
        # 403 rather than 401: 401 makes the browser offer its own credential
        # dialog, and there is no scheme here that dialog could satisfy.
        #
        # Registered before LookupError only for readability -- but note it
        # must come before the ValueError and Exception handlers, since
        # PermissionError is an OSError and would otherwise be reported as an
        # internal error by the catch-all.
        log.info("%s: %s", request.url.path, exc)
        return JSONResponse({"error": str(exc)}, status_code=403)

    @app.exception_handler(LookupError)
    def _missing(request: Request, exc: LookupError) -> JSONResponse:
        log.info("%s: %s", request.url.path, exc)
        return JSONResponse({"error": str(exc)}, status_code=404)

    @app.exception_handler(pydantic.ValidationError)
    def _invalid(request: Request, exc: pydantic.ValidationError) -> JSONResponse:
        # Registered *before* the ValueError handler matters: pydantic's
        # ValidationError is a ValueError subclass, and Starlette resolves
        # handlers by walking the MRO, so without this entry a model that
        # failed to build inside a handler would be reported as a conflict.
        log.exception("%s: model validation failed", request.url.path)
        return JSONResponse({"error": "invalid data — see the server log"}, status_code=500)

    @app.exception_handler(ValueError)
    def _conflict(request: Request, exc: ValueError) -> JSONResponse:
        # Raised by the repository's double-submit guards: a second tab
        # finishing the same attempt. A conflict, not a server fault.
        log.info("%s: %s", request.url.path, exc)
        return JSONResponse({"error": str(exc)}, status_code=409)

    @app.exception_handler(Exception)
    def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        log.exception("%s: unhandled error", request.url.path)
        return JSONResponse({"error": "internal error — see the server log"}, status_code=500)


# --- routes ----------------------------------------------------------------


def _register(app: FastAPI) -> None:
    _register_errors(app)
    for router in routes.ROUTERS:
        app.include_router(router)

    # Anything left under /api is a client bug, and it should say so in JSON.
    # Without this the catch-all mount below swallows it and StaticFiles
    # answers "405 Method Not Allowed" for a POST to a route that does not
    # exist — which reads as "wrong verb" rather than "wrong path".
    @app.api_route("/api/{rest:path}", methods=["GET", "POST"], include_in_schema=False)
    def api_not_found(rest: str) -> JSONResponse:
        return JSONResponse({"error": f"no such endpoint: /api/{rest}"}, status_code=404)

    # -- static ------------------------------------------------------------
    # Mounted last, at "/": routes match in registration order, so every
    # /api/* route above wins and this catches the rest. `html=True` serves
    # index.html for the bare "/".
    app.mount(
        "/",
        StaticAssets(directory=app.state.settings.path("static"), html=True),
        name="web",
    )


# --- entry point -----------------------------------------------------------


def _reexec() -> None:
    """Replace this process with a fresh copy of itself.

    `exec` rather than exit-and-relaunch because nothing supervises this
    server: run.cmd, boot.cmd and the preview tool each hold the process they
    started, and exec keeps the pid they are holding. No tab this time -- the
    page that asked is still open and reloads itself.
    """
    argv = [sys.executable, *sys.orig_argv[1:]]
    log.info("restarting: %s", " ".join(argv))
    logging.shutdown()
    os.environ["DASHBOARD_NO_BROWSER"] = "1"
    os.execv(sys.executable, argv)


class PortInUse(RuntimeError):
    """The configured port already has something listening on it."""


def port_is_free(host: str, port: int) -> bool:
    """Can we bind host:port right now?

    Checked up front rather than letting uvicorn discover it, because the
    failure needs to be a sentence about the port -- not a stack trace buried
    under whatever else is on the console.

    The question is "is someone already listening here", and on Linux and
    macOS that needs SO_REUSEADDR. Without it the bind also fails for about a
    minute after any shutdown, on the closed connections still in TIME_WAIT,
    so a restart was refused as "already in use" with nothing listening. With
    it, a live listener still refuses the bind (EADDRINUSE), which is the
    answer wanted; uvicorn binds the same way. Not on Windows, where
    SO_REUSEADDR lets a second socket take a port that is in use, and where
    TIME_WAIT never blocked a bind to begin with.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        if os.name != "nt":
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind((host, port))
        except OSError:
            return False
    return True


def main() -> None:
    import uvicorn

    cfg = settings()
    logs.setup(
        cfg.server.log_level, cfg.root / cfg.server.log_file if cfg.server.log_file else None
    )
    host, port = cfg.server.host, cfg.server.port
    # Bound to `host`, but *opened* at localhost when that host is loopback.
    # WebAuthn's relying-party ID has to be a domain, and an IP literal is not
    # one -- at `http://127.0.0.1:8502` the browser refuses the Hello ceremony
    # before any of this server's code runs, so the portfolio panel simply
    # never unlocks and says nothing useful about why. `localhost` is also a
    # secure context over plain HTTP, which is the other thing WebAuthn needs
    # and an IP on http cannot supply.
    url = f"http://{'localhost' if host in webauthn.LOOPBACK else host}:{port}"

    if not port_is_free(host, port):
        # Historically this was a stale pre-rewrite `python3 dashboard.py`
        # still holding the port from days earlier. The browser then opened
        # onto *that* server, so the symptom looked like a broken page rather
        # than a failed start.
        log.error(
            "%s is already in use — something else is serving this port.\n"
            "  Find it with:  ss -ltnp | grep %s\n"
            "  Stop it, or change [server].port in config.toml.",
            url,
            port,
        )
        raise SystemExit(1)

    app = create_app(cfg)
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host=host,
            port=port,
            log_config=None,  # logs.setup owns the handlers
            # A connection that never closes (an open editor socket) would
            # otherwise hold a shutdown -- and so a restart -- open forever.
            timeout_graceful_shutdown=5,
        )
    )
    # How `/api/restart` reaches the loop it is asking to stop.
    app.state.server = server
    # `DASHBOARD_NO_BROWSER` is for the one caller that wants everything in
    # config.toml except the tab: the logon task, which starts this at every
    # sign-in so the phone has something to send to. `open_browser = false` in
    # the file would be the obvious way to say it and is the wrong one -- it is
    # also how you launch it by hand, and a flag that turns the tab off for both
    # is a flag you turn back on and then forget about. An env var scopes the
    # difference to the caller that wants it.
    if cfg.server.open_browser and not os.environ.get("DASHBOARD_NO_BROWSER"):
        threading.Thread(target=_open_when_ready, args=(server, url), daemon=True).start()
    server.run()
    if getattr(app.state, "restart", False):
        _reexec()


def _open_when_ready(server: Any, url: str, timeout: float = 90.0) -> None:
    """Open the tab once the server is actually accepting connections.

    This was a flat `threading.Timer(0.8, ...)`, which assumed the server
    would be up within 0.8s of `main()` starting. Importing FastAPI from a
    venv on /mnt/c takes well over ten times that, so the tab reliably opened
    before there was anything to answer it -- and the browser cached a failure
    page for a server that came up fine a moment later.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if getattr(server, "started", False):
            _open(url)
            return
        if getattr(server, "should_exit", False):
            return  # startup failed; do not open a tab onto nothing
        time.sleep(0.1)
    log.warning("server did not come up within %ss; not opening a tab. Visit %s", timeout, url)


def _open(url: str) -> None:
    """Open a tab. Inside WSL the Windows browser is reached through cmd.exe."""
    windows_cmd = "/mnt/c/Windows/System32/cmd.exe"
    log.info("opening %s", url)
    try:
        if os.name != "nt" and os.path.exists(windows_cmd):
            subprocess.run([windows_cmd, "/c", "start", url], cwd="/mnt/c", capture_output=True)
        else:
            webbrowser.open(url)
    except OSError:
        log.warning("could not open a browser tab; visit %s", url)


if __name__ == "__main__":
    main()
