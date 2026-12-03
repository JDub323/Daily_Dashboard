"""The embedded editor: one websocket, one nvim, on a file the server picked.
Shared by the investigation write-up and the theorem scratch file.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect

from .. import logs, term, webauthn
from ..config import Settings
from ..db import Repository

log = logs.get(__name__)


async def serve_editor(
    ws: WebSocket, open_file: Callable[[Settings, Repository, Any], tuple[Path, Path]]
) -> None:
    """One websocket, one editor, on a file the *server* picked.

    Shared by the investigation write-up and the theorem recall boxes, which
    differ in nothing but which file they open -- so `open_file` is the whole
    of the difference, and it is handed the config, a repository and the query
    string rather than anything the client could shape into a path.

    The protocol is deliberately tiny and one-directional in each shape: the
    client sends JSON (`in` for keystrokes, `resize` for a window size), and
    the server sends raw bytes straight off the pty. Nothing the client sends
    is ever interpreted as a path, an argument or a command.

    Refused from anywhere but loopback. The rest of this app is equally
    unauthenticated but exposes readings and ratings; an editor is a shell, and
    `[server].host` is a line somebody could widen without thinking about what
    is behind this one.
    """
    client = ws.client.host if ws.client else None
    if client not in webauthn.LOOPBACK and client != "testclient":
        await ws.close(code=1008, reason="the editor is loopback-only")
        return

    cfg: Settings = ws.app.state.settings
    repo = Repository(ws.app.state.db.conn)
    await ws.accept()

    try:
        path, cwd = open_file(cfg, repo, ws.query_params)
        editor = term.resolve_editor(cfg.editor.editor)
    except (ValueError, LookupError, term.TerminalError) as e:
        # Reported down the socket rather than as a close reason: the panel
        # has a terminal on screen by now, and a line of text in it is read
        # where a close code is not.
        await ws.send_bytes(f"\r\n\x1b[31m{e}\x1b[0m\r\n".encode())
        await ws.close()
        return

    session = term.Session.spawn(editor, cfg.editor.commands, path, cwd=cwd)
    log.info("editor %d opened %s", session.pid, path.name)

    loop = asyncio.get_running_loop()
    outbound: asyncio.Queue[bytes | None] = asyncio.Queue()

    async def pump() -> None:
        """Queue -> socket. One task, so frames keep the pty's order."""
        while True:
            chunk = await outbound.get()
            if chunk is None:
                return
            await ws.send_bytes(chunk)

    async def keys() -> None:
        """Socket -> pty. The only thing that reads from the client."""
        while True:
            message = await ws.receive_json()
            kind = message.get("t")
            if kind == "in":
                session.write(str(message.get("d", "")).encode())
            elif kind == "resize":
                session.resize(int(message.get("rows", 24)), int(message.get("cols", 80)))

    tasks = [
        asyncio.create_task(term.bridge(outbound, session, loop)),
        asyncio.create_task(pump()),
        asyncio.create_task(keys()),
    ]
    try:
        # Whichever ends first ends the session: the editor quitting, the tab
        # closing, or the socket dropping. All three mean the same thing here,
        # so none of them is special-cased.
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    except WebSocketDisconnect:
        pass
    finally:
        for task in tasks:
            task.cancel()
        # Off-thread: close() waits on the editor to die and would otherwise
        # stall every other request for up to `GRACE_SECONDS`.
        await loop.run_in_executor(None, session.close)
        log.info("editor %d closed", session.pid)
        with contextlib.suppress(RuntimeError):
            await ws.close()
