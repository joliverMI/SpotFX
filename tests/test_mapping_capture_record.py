"""EACH FOOTPRINT KEEPS THE SETTINGS IT WAS TAKEN UNDER.

Intent (step 7 of the accepted camera mapping plan): a mapped record keeps
the level sent, the fixture's firmware brightness at capture, the pinned
exposure, the pinned white balance and an optional red, green and blue mean.
The fields are additive: a map written before them loads with them empty and
is not rewritten, and the colour mean stays empty while frames are grey.
"""
from __future__ import annotations

import asyncio
import json

import numpy as np

from spectra.models.room_map import AxisCalibration, Point, RoomMap
from spectra.services import (capture_settings, carriers, light_field,
                              mapping_session, room_mapping)

AXIS = AxisCalibration(kind="vertical", floor=Point(x=0.5, y=1.0),
                       ceiling=Point(x=0.5, y=0.0))

#: A copy carrier in front of two WLED strips, and a Hue bulb on its own.
#: `tv-strip` is the strip's own idle virtual, which the run maps through.
DEVICES = [
    {"id": "tv-strip", "type": "wled", "virtuals": ["wrap", "tv-strip"]},
    {"id": "sconce", "type": "wled", "virtuals": ["wrap"]},
    {"id": "bulb", "type": "hue", "virtuals": ["lamp"]},
]


def _virtual(segments, mapping="span", active=True):
    return {"active": active, "pixel_count": 20,
            "config": {"grouping": 1, "mapping": mapping},
            "segments": [[d, 0, 19, False] for d in segments],
            "effect": {"type": "singleColor", "config": {}} if active else {}}


class _Wled:
    def __init__(self, bri):
        self.bri = bri

    async def get_brightness(self):
        return self.bri


class _Device:
    def __init__(self, id, type, bri=None):
        self.id, self.type = id, type
        self.wled = None if bri is None else _Wled(bri)


class _Camera(capture_settings.SessionCameraDouble):
    """A native camera's lock report, held in the session's real LockState,
    and a lit frame that alternates with the dark reference."""
    pose_id = "pose-7"
    run_abort = None

    def __init__(self):
        self.lock = mapping_session.LockState(
            reported=True, exposure_locked=True, white_balance_locked=True,
            exposure_mode="manual", white_balance_mode="manual",
            exposure_time=250.0, gain=64.0, white_balance=4600.0)
        self.dark_next = True

    def refusal(self):
        return None

    async def gather(self, seconds, min_frames=1):
        value = 0.0 if self.dark_next else 128.0
        self.dark_next = not self.dark_next
        grid = np.full((36, 64), value, dtype=np.float64)
        return [grid, grid], [int(value)] * 2


def _deps(devices=DEVICES):
    virtuals = {
        "wrap": _virtual(["tv-strip", "sconce"], mapping="copy"),
        "tv-strip": _virtual(["tv-strip"], active=False),
        "lamp": _virtual(["bulb"]),
    }

    async def get_virtuals():
        return virtuals

    async def chains():
        return carriers.devices_by_carrier(devices)

    async def fixtures():
        return [_Device("tv-strip", "wled", 26), _Device("sconce", "wled", 255),
                _Device("bulb", "hue")]

    async def set_active(vid):
        virtuals[vid]["active"] = True

    async def set_idle(vid):
        virtuals[vid]["active"] = False

    async def open_hold(program, intensity, **kwargs):
        return {"held": True}

    async def nothing(*args):
        return None

    return room_mapping.RunDeps(
        session=_Camera(), get_virtuals=get_virtuals, carrier_devices=chains,
        fixture_devices=fixtures, activate=set_active, deactivate=set_idle,
        reactivate=set_active, open_hold=open_hold, close_hold=nothing,
        sleep=nothing, spectra_owns=lambda: True)


def test_a_run_keeps_what_it_sent_and_what_the_camera_and_fixtures_read():
    room = RoomMap(name="Room", carrier_ids=["wrap", "lamp"], axis=AXIS)

    result = asyncio.run(room_mapping.run_mapping(room, _deps(),
                                                  granularity="block",
                                                  block_pixels=20))

    assert result.ok, result.reason
    [wrap] = room.emitters_for_carrier("wrap")
    assert wrap.capture.level_sent == 1.0
    assert wrap.capture.exposure_time == 250.0
    assert wrap.capture.white_balance == 4600.0
    # Mapped through the TV strip alone: the sconce the carrier also copies
    # to was never lit, so its brightness says nothing about this record.
    assert wrap.capture.firmware_brightness == {"tv-strip": 26}
    # A Hue bulb has no master brightness to read: unknown, never 255.
    [lamp] = room.emitters_for_carrier("lamp")
    assert lamp.capture.firmware_brightness == {"bulb": None}
    assert wrap.rgb_mean is None


def test_a_lit_strip_the_listing_does_not_name_borrows_no_other_brightness():
    listing = [{**d, "virtuals": [v for v in d["virtuals"] if v != "tv-strip"]}
               for d in DEVICES]
    room = RoomMap(name="Room", carrier_ids=["wrap"], axis=AXIS)

    result = asyncio.run(room_mapping.run_mapping(
        room, _deps(listing), granularity="block", block_pixels=20))

    assert result.ok, result.reason
    [wrap] = room.emitters_for_carrier("wrap")
    assert wrap.capture.firmware_brightness == {}


def test_a_map_from_before_these_fields_loads_empty_and_is_left_on_disk(tmp_path):
    old = {"rooms": [{
        "id": "abc123", "name": "Room", "carrier_ids": ["wrap"],
        "footprints": [{
            "emitter_id": "wrap", "label": "wrap", "virtual_ids": ["wrap"],
            "grid": [0.5] * (64 * 36), "weight": 1152.0,
            "capture": {"pose_id": "pose-1", "exposure_locked": True,
                        "white_balance_locked": True,
                        "captured_at": 1790000000.0, "dark_frames": 2,
                        "lit_frames": 2},
        }],
    }]}
    path = tmp_path / "room_maps.json"
    path.write_text(json.dumps(old))

    [room] = light_field.load_rooms(path)

    fp = room.footprint("wrap")
    assert fp.mapped and fp.capture.pose_id == "pose-1"
    assert fp.capture.level_sent is None
    assert fp.capture.firmware_brightness == {}
    assert fp.capture.exposure_time is None
    assert fp.capture.white_balance is None
    assert fp.rgb_mean is None
    assert json.loads(path.read_text()) == old
