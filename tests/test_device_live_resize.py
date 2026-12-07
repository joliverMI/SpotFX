"""A LIVE DEVICE RESIZE MUST APPLY WITHOUT A RESTART — 2026-12-06, the
Holiday Strip (`holiday-strip`, WLED, DDP) growing from 100 to 200 LEDs.

WHAT HAPPENED. DJ called the device-edit endpoint on the running room —
PUT /spectra/api/devices/holiday-strip {"config": {"pixel_count": 200}} —
which reaches fx.facade._device_put -> the vendored Device.update_config ->
Virtual.update_segments. It returned 400: "device config rejected: could
not broadcast input array from shape (200,3) into shape (100,3)". The
device's own `_pixels` buffer is only ever (re)sized in `activate()`,
which is never called again while the device is already active — so it
stays the OLD size forever once the room is up. That silently drops every
later write to the new length (the shape guard in `update_pixels` skips a
mismatched assignment) and, with `flush_on_deactivate` on, crashes
outright the instant anything assigns a NEW-length zero-fill into it
directly: `Device.clear_virtual_segments`'s flush-on-deactivate zeroing,
reached either from `update_segments`'s own internal deactivate/activate
dance or from `Device.update_config`'s second re-sync loop, once the
segment metadata it reads has already caught up to the new length while
`_pixels` has not.

THE FIX (fx/devices/__init__.py):
  1. `Device.update_config` now resizes `self._pixels` to the new
     pixel_count itself, right after validating the config and before
     anything below (segment re-activation, a possible flush-on-deactivate
     zero-fill) touches it — existing pixels are kept (truncated or
     zero-padded), not cleared, so a shrink doesn't blank the strip for no
     reason.
  2. `Device.clear_virtual_segments`'s flush-on-deactivate zero-fill now
     clips the segment it is zeroing to `self._pixels`'s ACTUAL bounds and
     sizes the zero array from that clipped range — not the segment's own
     width — so it can never raise a broadcast error regardless of which
     side (segment metadata or the pixel buffer) updates first.

Together these mean pixel_count can change live, growing or shrinking,
with the device already active and rendering, and the room needs no
restart. Offline throughout: fx.headless's dummy-device harness, no real
WLED, no network, no live fx-live storage, no spectra process.
"""
from __future__ import annotations

import asyncio
import json
import os

import numpy as np
import pytest

from fx import facade, headless
from fx.consts import CONFIGURATION_VERSION
from fx.host import FxHost

DEVICE_ID = "holiday-strip"


def _config(config_dir: str, pixel_count: int, *, flush_on_deactivate: bool):
    os.makedirs(config_dir, exist_ok=True)
    devices = [{"id": DEVICE_ID, "type": "dummy",
                "config": {"name": DEVICE_ID, "pixel_count": pixel_count}}]
    virtuals = [{"id": DEVICE_ID, "is_device": DEVICE_ID,
                 "auto_generated": False,
                 "config": {"name": DEVICE_ID},
                 "segments": [[DEVICE_ID, 0, pixel_count - 1, False]]}]
    with open(os.path.join(config_dir, "config.json"), "w") as fh:
        json.dump({"configuration_version": CONFIGURATION_VERSION,
                   "flush_on_deactivate": flush_on_deactivate,
                   "devices": devices, "virtuals": virtuals}, fh)


async def _started(tmp_path, old_count: int, *, flush_on_deactivate: bool):
    config_dir = str(tmp_path / f"fx-{old_count}-{flush_on_deactivate}")
    _config(config_dir, old_count, flush_on_deactivate=flush_on_deactivate)
    headless.silence_audio()
    host = FxHost(config_dir)
    await host.start()
    host.audio = headless.SyntheticAudioSource()
    facade.set_host(host)
    virtual = host.virtuals.get(DEVICE_ID)
    device = host.devices.get(DEVICE_ID)
    # Build up an active, rendering effect on this device's own virtual —
    # is_device == device.id, not auto_generated — exactly holiday-strip's
    # own shape, and render a few real frames so _pixels, the effect's own
    # buffer, and the segment metadata all carry real OLD-sized state
    # before the resize, not just freshly-zeroed arrays.
    effect = headless.attach_effect(
        host, virtual, "singleColor", {"color": "#ff8000", "brightness": 1.0}
    )
    with headless.fake_clock() as clock:
        headless.render_frames(virtual, 3, clock=clock)
    return host, device, virtual, effect


async def _resize_via_endpoint(device_id: str, new_count: int):
    """The exact path PUT /spectra/api/devices/{id} reaches: fx.facade's
    own dispatcher, not a direct Device.update_config() call."""
    return await facade.handle(
        "PUT", f"/api/devices/{device_id}", json={"config": {"pixel_count": new_count}}
    )


@pytest.mark.parametrize("flush_on_deactivate", [False, True])
@pytest.mark.parametrize("old_count,new_count", [(100, 200), (200, 100)])
def test_live_resize_through_the_endpoint_no_longer_crashes(
    tmp_path, old_count, new_count, flush_on_deactivate
):
    """THE REGRESSION TEST: before the fix, growing (or shrinking) an
    already-active device's pixel_count through the facade PUT the real
    endpoint uses fails with the exact reported 400 — "device config
    rejected: could not broadcast input array from shape (new,3) into
    shape (old,3)" — whenever flush_on_deactivate is on (the Admiral's
    live setting). It must now succeed either way."""

    async def run():
        host, device, virtual, effect = await _started(
            tmp_path, old_count, flush_on_deactivate=flush_on_deactivate
        )
        try:
            resp = await _resize_via_endpoint(DEVICE_ID, new_count)
            assert resp.status_code == 200, resp.json()
            assert device.pixel_count == new_count
            assert device._pixels.shape == (new_count, 3)
            # The restore-on-failure path must not have fired: segments
            # land on the NEW length, not reverted to the old one.
            assert virtual._segments == [
                [DEVICE_ID, 0, new_count - 1, False, 0]
            ]
        finally:
            facade.set_host(None)
            await host.shutdown()

    asyncio.run(run())


@pytest.mark.parametrize("flush_on_deactivate", [False, True])
@pytest.mark.parametrize("old_count,new_count", [(100, 200), (200, 100)])
def test_resized_device_renders_the_full_new_length(
    tmp_path, old_count, new_count, flush_on_deactivate
):
    """Not just "doesn't crash" — a live resize must actually APPLY: every
    pixel of the new length must be lit on the very next frame, with no
    restart. Before the fix, _pixels stayed the OLD size forever, so a
    grow silently dropped every write past the old length (the shape
    guard in update_pixels skips the mismatched assignment) and the strip
    never actually showed the extra LEDs."""

    async def run():
        host, device, virtual, effect = await _started(
            tmp_path, old_count, flush_on_deactivate=flush_on_deactivate
        )
        try:
            resp = await _resize_via_endpoint(DEVICE_ID, new_count)
            assert resp.status_code == 200, resp.json()

            with headless.fake_clock() as clock:
                frames = headless.render_frames(virtual, 3, clock=clock)
            last = frames[-1]
            assert last.shape == (new_count, 3)
            lit = (last != 0).any(axis=1).sum()
            assert lit == new_count, (
                f"expected all {new_count} pixels lit after a live resize, "
                f"got {lit}"
            )
            assert device._pixels.shape == (new_count, 3)
        finally:
            facade.set_host(None)
            await host.shutdown()

    asyncio.run(run())


def test_restore_on_failure_still_holds_for_a_genuinely_invalid_resegment(
    tmp_path,
):
    """The fix must not weaken Virtual.update_segments' own restore path:
    a segment set that fails for a real reason (here, a segment naming a
    device that was never registered) must still raise and leave the
    virtual's segments exactly as they were."""

    async def run():
        host, device, virtual, effect = await _started(
            tmp_path, 100, flush_on_deactivate=False
        )
        try:
            original_segments = list(virtual._segments)

            bad_segments = [["no-such-device", 0, 49, False]]
            with pytest.raises(Exception):
                virtual.update_segments(bad_segments)

            assert virtual._segments == original_segments
        finally:
            facade.set_host(None)
            await host.shutdown()

    asyncio.run(run())
