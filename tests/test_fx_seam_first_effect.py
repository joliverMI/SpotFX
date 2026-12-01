"""A FRESHLY REGISTERED FIXTURE MUST NOT BE ABLE TO FAIL A SCENE FIRE.

Found live, 2026-11-30. A new 100-LED WLED was registered through the
device page's own create path (POST /api/devices ->
device_console.create_device), which makes the device AND the virtual that
renders onto it — but gives that virtual no effect. The Admiral then added
it to the `Strips` device category. Every scene with a `Strips` entry
resolves that category afresh at compile time, so the next fire addressed
the new strip and came back:

    fire failed: fx facade 400 "Virtual holiday-strip has no active effect"

fx/facade.py::_effects_put refuses an UPDATE on a virtual with nothing to
update (the fork's own PUT does the same), and fx_seam's write loop
raise_for_status()es each write in turn — so the refusal did not merely skip
the new strip, it took down every write QUEUED AFTER it. In his room that
was the single-colour write that follows the strips: the porch rail and the
dining table silently never got painted.

Two assertions, both on the real pipeline (isolated tmp_path dummy host, no
live storage and no network):

  1. The never-painted virtual ends up running the effect the write asked
     for — set through the CREATE, which is the only call that can.
  2. The write queued AFTER it still lands. This is the half that was
     actually damaging: it is asserted on the write's own target, not on a
     return value.
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fx import headless, light_ownership as lo
from fx.host import FxHost

_ORIGINAL_OWNERSHIP_FILE = lo.OWNERSHIP_FILE

#: The id device_console.create_device would mint for a fixture named like
#: his, and the shape it writes for the virtual.
FRESH = "fresh-strip"
PIXELS = 16


def _run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def _restore_ownership_file():
    yield
    lo.OWNERSHIP_FILE = _ORIGINAL_OWNERSHIP_FILE


async def _host_with_a_fresh_fixture(tmp_path, sub: str) -> FxHost:
    """One painted virtual (the room as it already is) plus one freshly
    registered device whose virtual has NO effect — exactly what
    device_console.create_device leaves behind."""
    config_dir = tmp_path / sub
    headless.write_headless_config(
        str(config_dir),
        initial_effect={"type": "singleColor", "config": {"color": "#000080"}})
    path = config_dir / "config.json"
    cfg = json.loads(path.read_text(encoding="utf-8"))
    cfg["devices"].append({
        "id": FRESH, "type": "dummy",
        "config": {"name": FRESH, "pixel_count": PIXELS}})
    cfg["virtuals"].append({
        "id": FRESH, "is_device": FRESH, "auto_generated": False,
        "config": {"name": FRESH, "icon_name": "mdi:led-strip",
                   "mapping": "span", "rows": 1},
        "segments": [[FRESH, 0, PIXELS - 1, False]]})
    path.write_text(json.dumps(cfg), encoding="utf-8")
    headless.silence_audio()
    host = FxHost(str(config_dir))
    host.audio = headless.SyntheticAudioSource()
    await host.start()
    return host


def test_a_virtual_with_no_effect_is_given_one_instead_of_failing_the_fire(tmp_path):
    from fx import facade
    from spectra.services import fx_seam

    async def main():
        host = await _host_with_a_fresh_fixture(tmp_path, "first-effect")
        facade.set_host(host)
        lo.OWNERSHIP_FILE = tmp_path / "ownership.json"
        lo._save(lo.OwnershipRecord(owner=lo.SPECTRA))
        fresh = host.virtuals.get(FRESH)
        painted = host.virtuals.get(headless.DEFAULT_VIRTUAL_ID)
        assert fresh is not None and fresh.active_effect is None, \
            "the fixture under test must start with no effect at all"
        assert painted.active_effect.type == "singleColor"
        try:
            # The new fixture FIRST, so the old code aborts before the
            # second write — the scene-fire shape that lost his singles.
            await fx_seam.apply_writes(
                [{"virtual_id": FRESH, "effect_type": "melt",
                  "config": {"gradient": "#0b7a2f", "brightness": 0.6}},
                 {"virtual_id": headless.DEFAULT_VIRTUAL_ID,
                  "effect_type": "power",
                  "config": {"gradient": "#d10f1f", "brightness": 0.7}}],
                transition_ms=400)
            assert fresh.active_effect is not None, \
                "the never-painted virtual was left with no effect"
            assert fresh.active_effect.type == "melt"
            assert fresh.active_effect.config["brightness"] == 0.6
            assert painted.active_effect.type == "power", \
                "the write queued after the fresh fixture was never sent"
        finally:
            facade.set_host(None)
            await host.shutdown()

    _run(main())


def test_the_seam_counts_the_first_effect_it_set(tmp_path):
    """Observability, the same reason type_switches_landed is counted: a
    first effect being set is ordinary once and odd every minute."""
    from fx import facade
    from spectra.services import fx_seam

    async def main():
        host = await _host_with_a_fresh_fixture(tmp_path, "counted")
        facade.set_host(host)
        lo.OWNERSHIP_FILE = tmp_path / "ownership.json"
        lo._save(lo.OwnershipRecord(owner=lo.SPECTRA))
        before = fx_seam.stats()["first_effects_set"]
        try:
            await fx_seam.apply_writes(
                [{"virtual_id": FRESH, "effect_type": "melt",
                  "config": {"gradient": "#0b7a2f"}}], transition_ms=0)
            assert fx_seam.stats()["first_effects_set"] == before + 1
            # A SECOND write to the same virtual is an ordinary update now:
            # it must NOT come back through the create path again.
            await fx_seam.apply_writes(
                [{"virtual_id": FRESH, "effect_type": "melt",
                  "config": {"gradient": "#ffffff"}}], transition_ms=0)
            assert fx_seam.stats()["first_effects_set"] == before + 1
        finally:
            facade.set_host(None)
            await host.shutdown()

    _run(main())


def test_any_other_refusal_still_raises(tmp_path):
    """The narrowness is the point: a write to a virtual that does not exist
    is a real error and must still fail the fire, exactly as before."""
    from fx import facade
    from spectra.services import fx_seam

    async def main():
        host = await _host_with_a_fresh_fixture(tmp_path, "other-refusal")
        facade.set_host(host)
        lo.OWNERSHIP_FILE = tmp_path / "ownership.json"
        lo._save(lo.OwnershipRecord(owner=lo.SPECTRA))
        try:
            with pytest.raises(Exception) as exc:
                await fx_seam.apply_writes(
                    [{"virtual_id": "no-such-virtual", "effect_type": "melt",
                      "config": {}}], transition_ms=0)
            assert "not found" in str(exc.value).lower()
        finally:
            facade.set_host(None)
            await host.shutdown()

    _run(main())


def test_the_detector_only_matches_that_one_refusal():
    """Unit-level, so the guard cannot quietly widen: the shape fx/facade.py
    actually returns, and the shapes it must ignore."""
    from fx.facade import FacadeResponse, _invalid
    from spectra.services.fx_seam import _refuses_for_no_effect

    assert _refuses_for_no_effect(_invalid("Virtual holiday-strip has no active effect"))
    assert not _refuses_for_no_effect(_invalid("Virtual holiday-strip was not found"))
    assert not _refuses_for_no_effect(FacadeResponse({"status": "success"}, 200))
    assert not _refuses_for_no_effect(FacadeResponse(
        {"payload": {"reason": "has no active effect"}}, 500)), \
        "only a 400 or 200 is this refusal"
    assert not _refuses_for_no_effect(FacadeResponse({"payload": "not-a-dict"}, 400))


def test_the_detector_also_matches_the_real_ledfx_200_shape():
    """The real external LedFX server (ledfx/api/__init__.py's
    invalid_request) answers this exact refusal with resp_code defaulted to
    200 "so that snackbar works" — a different status code than the
    in-process facade's 400, carrying the identical body. Both must be
    recognised, and an ordinary 200 success must not be mistaken for it."""
    from fx.facade import FacadeResponse
    from spectra.services.fx_seam import _refuses_for_no_effect

    assert _refuses_for_no_effect(FacadeResponse({
        "status": "failed",
        "payload": {"type": "error",
                    "reason": "Virtual holiday-strip has no active effect"}},
        200))
    assert not _refuses_for_no_effect(FacadeResponse({
        "status": "failed",
        "payload": {"type": "error", "reason": "Virtual x was not found"}},
        200)), "a 200 refusal for a different reason is a real error"
    assert not _refuses_for_no_effect(FacadeResponse(
        {"status": "success", "payload": {}}, 200)), \
        "an ordinary successful 200 must never read as this refusal"


def test_over_http_a_200_with_a_failed_body_is_also_this_refusal(tmp_path, monkeypatch):
    """Behavioral, on the SPOT_EFFECTS/HTTP routing branch the facade-owning
    tests above never reach: the real external LedFX's refusal arrives as
    HTTP 200 with a failed body (see above), not the facade's 400. Before
    this fix neither `_refuses_for_no_effect` nor httpx's own
    `raise_for_status()` caught it, so the write silently vanished. Stubbed
    to the exact real-server shape, not the facade's."""
    import httpx

    from spectra import config
    from spectra.services import fx_seam

    lo.OWNERSHIP_FILE = tmp_path / "ownership.json"
    lo._save(lo.OwnershipRecord(owner=lo.SPOT_EFFECTS))
    monkeypatch.setattr(config, "ledfx_url", lambda: "http://ledfx.test")

    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.method == "PUT" and \
                request.url.path == f"/api/virtuals/{FRESH}/effects":
            return httpx.Response(200, json={
                "status": "failed",
                "payload": {"type": "error",
                            "reason": f"Virtual {FRESH} has no active effect"}})
        return httpx.Response(200, json={"status": "success"})

    real_client = httpx.AsyncClient

    def factory(*a, **kw):
        kw["transport"] = httpx.MockTransport(handler)
        return real_client(*a, **kw)
    monkeypatch.setattr(httpx, "AsyncClient", factory)

    async def main():
        await fx_seam.apply_writes(
            [{"virtual_id": FRESH, "effect_type": "melt",
              "config": {"gradient": "#0b7a2f"}},
             {"virtual_id": "second", "effect_type": "power",
              "config": {"gradient": "#d10f1f"}}])

    _run(main())
    assert ("POST", f"/api/virtuals/{FRESH}/effects") in calls, \
        "the 200-with-failed-body refusal must still trigger the CREATE"
    assert ("PUT", "/api/virtuals/second/effects") in calls, \
        "the write queued after the refusal must still be sent over HTTP"


def test_over_http_a_200_with_a_failed_body_for_another_reason_still_raises(
        tmp_path, monkeypatch):
    """The real external LedFX defaults EVERY `invalid_request` failure's
    `resp_code` to 200, not just the "has no active effect" refusal —
    e.g. a write addressed to a virtual id LedFX no longer has comes back
    "Virtual with ID X not found" at HTTP 200 too. `raise_for_status()`
    alone is a no-op on a 200, so without `_raise_for_failed_body` this
    would return as if the write had landed. It must raise instead, exactly
    like the equivalent 400 from the in-process facade already does."""
    import httpx

    from spectra import config
    from spectra.services import fx_seam

    lo.OWNERSHIP_FILE = tmp_path / "ownership.json"
    lo._save(lo.OwnershipRecord(owner=lo.SPOT_EFFECTS))
    monkeypatch.setattr(config, "ledfx_url", lambda: "http://ledfx.test")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "status": "failed",
            "payload": {"type": "error",
                        "reason": f"Virtual with ID {FRESH} not found"}})

    real_client = httpx.AsyncClient

    def factory(*a, **kw):
        kw["transport"] = httpx.MockTransport(handler)
        return real_client(*a, **kw)
    monkeypatch.setattr(httpx, "AsyncClient", factory)

    async def main():
        await fx_seam.apply_writes(
            [{"virtual_id": FRESH, "effect_type": "melt",
              "config": {"gradient": "#0b7a2f"}}])

    with pytest.raises(Exception) as exc:
        _run(main())
    assert "not found" in str(exc.value).lower(), \
        "a 200-with-failed-body refusal for any OTHER reason is a real " \
        "error and must still raise, not vanish silently"
