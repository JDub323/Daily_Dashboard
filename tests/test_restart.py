"""The restart control: who may press it, and what pressing it does.

The server has no auth and binds every interface, and the phone reaches it
through `tailscale serve` -- which connects from 127.0.0.1. So "is the client
loopback" alone would let the phone restart the laptop; these pin each of the
other doors shut as well.
"""

from __future__ import annotations

import time

import pytest
from starlette.requests import Request

from dashboard.routes import system

LOCAL = "http://localhost:8502"


class FakeServer:
    should_exit = False


def request(client="127.0.0.1", host="localhost:8502", origin=LOCAL, extra=()):
    headers = [(b"host", host.encode())]
    if origin is not None:
        headers.append((b"origin", origin.encode()))
    headers += [(k.encode(), v.encode()) for k, v in extra]
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/restart",
            "headers": headers,
            "client": (client, 50000),
        }
    )


def test_the_laptops_own_page_may_restart():
    assert system.restart_refusal(request()) is None
    assert (
        system.restart_refusal(request(host="127.0.0.1:8502", origin="http://127.0.0.1:8502"))
        is None
    )


@pytest.mark.parametrize(
    "why, req",
    [
        ("a tailnet device", request(client="100.101.102.103")),
        (
            "the phone through tailscale serve",
            request(extra=[("x-forwarded-for", "100.101.102.103")]),
        ),
        (
            "tailscale serve's identity header",
            request(extra=[("tailscale-user-login", "someone@example.com")]),
        ),
        (
            "a page on another host",
            request(host="laptop.tailnet.ts.net", origin="https://laptop.tailnet.ts.net"),
        ),
        ("another site open in the browser", request(origin="https://evil.example")),
        ("no origin at all", request(origin=None)),
    ],
)
def test_everything_else_is_refused(why, req):
    assert system.restart_refusal(req), why


def test_boot_names_this_process(client):
    assert client.get("/api/boot").json() == {"boot": system.BOOT_ID}


def test_a_refused_restart_is_a_403_and_stops_nothing(client):
    fake = client.app.state.server = FakeServer()
    response = client.post("/api/restart")  # Host: testserver, no Origin
    assert response.status_code == 403
    time.sleep(0.3)
    assert not fake.should_exit


def test_restart_without_main_says_so(client):
    response = client.post(f"{LOCAL}/api/restart", headers={"origin": LOCAL})
    assert response.status_code == 409


def test_restart_stops_the_server_and_marks_it_for_re_exec(client):
    fake = client.app.state.server = FakeServer()
    response = client.post(f"{LOCAL}/api/restart", headers={"origin": LOCAL})
    assert response.status_code == 202
    assert response.json() == {"boot": system.BOOT_ID}
    assert client.app.state.restart is True
    deadline = time.monotonic() + 2
    while not fake.should_exit and time.monotonic() < deadline:
        time.sleep(0.02)
    assert fake.should_exit
