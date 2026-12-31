"""The kiosk view's framing header (song-layout-plan, data/ui-layout-plan/
report.md's kiosk section) — Home Assistant hosts /?kiosk=1 in a dashboard-
tab iframe, which the browser refuses with no frame-ancestors allow-list.
spectra/app.py's middleware sets it on every response; spectra/config.py's
kiosk_frame_ancestors() is the one definition, overridable by env."""
from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

from fastapi.testclient import TestClient

from spectra import config
from spectra.app import create_app


def _client():
    return TestClient(create_app())


def test_default_origins_are_rivers_two_home_assistant_addresses():
    by_name, by_address = config.kiosk_frame_ancestors()
    assert by_name == "http://homeassistant.local:8123"
    url = urlsplit(by_address)
    assert by_address == f"http://{url.hostname}:8123"
    # A documentation address here would shut the wall kiosk out, and
    # is_private is true for those too.
    assert ipaddress.ip_address(url.hostname) in ipaddress.ip_network("192.168.0.0/16")


def test_every_response_carries_the_header():
    body = _client().get("/api/status").json()
    resp = _client().get("/api/status")
    assert body["app"] == "SPECTRA"
    assert resp.headers["content-security-policy"] == (
        "frame-ancestors " + " ".join(config.kiosk_frame_ancestors()))


def test_env_override_replaces_the_default(monkeypatch):
    monkeypatch.setenv("SPECTRA_KIOSK_FRAME_ANCESTORS", "http://other:1234")
    assert config.kiosk_frame_ancestors() == ["http://other:1234"]
    resp = _client().get("/api/status")
    assert resp.headers["content-security-policy"] == "frame-ancestors http://other:1234"


def test_empty_override_means_nobody_may_frame_it(monkeypatch):
    monkeypatch.setenv("SPECTRA_KIOSK_FRAME_ANCESTORS", "")
    assert config.kiosk_frame_ancestors() == []
    resp = _client().get("/api/status")
    assert resp.headers["content-security-policy"] == "frame-ancestors 'none'"
