"""Stand-down: hand the lights to the other engine and say what is left open;
and, on the way back, check that the other engine has let go of them.

The order is the design. The record names `engine` first, in one step with
freezing the output (handover.yield_to_engine), so every write gate sheds
while each light still shows its last picture. Only then does the drawing
stack stop, without telling a strip to let go and without fading a Hue bulb.

The report is read from the running objects and the Hue bridges, never from
the teardown's return. A report that is not `ok` leaves the record naming
`engine`: the switch decides what happens next, and asking again retries
whatever is still open.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path

import httpx

from spectra import config
from spectra.services import ambient
from spectra.services import handover as handover_svc
from spectra.services.live_host import live

logger = logging.getLogger(__name__)

#: A bridge reports a stopped area as inactive a moment after the stop.
HUE_STATUS_READS = 4
HUE_STATUS_GAP_S = 0.5

#: Longer than any strip holds its last frame (the longest realtime timeout in
#: the house is 50 s), so one nobody writes to reads idle by the end.
OTHER_ENGINE_SETTLE_S = 75.0
OTHER_ENGINE_GAP_S = 2.0
STRIP_READ_TIMEOUT_S = 2.0

#: The drivers' open transports, by the attribute that holds each.
_SENDER_HANDLES = ("_sock", "_sacn", "serial")

#: What the drawing stack held when it was stood down, kept until a report
#: finds it all closed: the live host forgets it as teardown begins.
_devices: dict = {}
_virtuals: list = []


def _is_open(device) -> bool:
    senders = (device, getattr(device, "subdevice", None))
    return any(getattr(sender, handle, None) is not None
               for sender in senders if sender is not None
               for handle in _SENDER_HANDLES)


def _render_threads() -> list[str]:
    return sorted(v.id for v in _virtuals
                  if (thread := getattr(v, "_thread", None)) is not None
                  and thread.is_alive())


def _configured(kind: str, config_dir=None) -> dict[str, dict]:
    """{device id: driver config} of one type in the fx-live config. Raises
    when the file is there and cannot be read: an unknown list of lights is
    not an empty one."""
    path = Path(str(config_dir or config.FX_LIVE_CONFIG_DIR)) / "config.json"
    try:
        stored = json.loads(path.read_text()).get("devices") or []
    except FileNotFoundError:
        stored = []
    return {d["id"]: d.get("config") or {} for d in stored
            if d.get("type") == kind}


def _hue_areas() -> dict[str, dict]:
    """Every Hue area the stood-down stack held or the fx-live config names."""
    areas = _configured("hue")
    areas.update({did: dict(d._config) for did, d in _devices.items()
                  if d.type == "hue"})
    return areas


async def _hue_status(cfg: dict) -> dict:
    try:
        async with ambient._bridge_client(cfg) as client:
            data = (await ambient._hue_get(
                client, "/clip/v2/resource/entertainment_configuration/"
                        f"{cfg['entertainment_id']}"))["data"][0]
        status = str(data["status"]).lower()
    except Exception as exc:                                # noqa: BLE001
        logger.warning("stand-down: could not read a Hue area: %r", exc)
        return {"status": "unreadable", "ours": False}
    streamer = (data.get("active_streamer") or {}).get("rid")
    return {"status": status,
            "ours": streamer is not None
            and streamer == cfg.get("hue_application_id")}


async def _settled_hue_status(cfg: dict) -> dict:
    for attempt in range(HUE_STATUS_READS):
        answer = await _hue_status(cfg)
        if answer["status"] != "active" or attempt == HUE_STATUS_READS - 1:
            break
        await asyncio.sleep(HUE_STATUS_GAP_S)
    return answer


async def _wait_for_hue_starts() -> None:
    """A session start already being sent finishes (and stops itself, the
    record naming `engine`) before the bridges are asked."""
    for device in _devices.values():
        lock = getattr(type(device), "_activation_lock", None)
        if lock is not None:
            if await asyncio.to_thread(lock.acquire, True, 15.0):
                lock.release()


async def _report() -> dict:
    await _wait_for_hue_starts()
    hue: dict[str, dict] = {}
    hue_known = True
    try:
        areas = _hue_areas()
    except Exception as exc:                                # noqa: BLE001
        logger.error("stand-down: the fx-live config is unreadable: %r", exc)
        areas, hue_known = {}, False
    for did, cfg in sorted(areas.items()):
        hue[did] = await _settled_hue_status(cfg)
    open_senders = sorted(d for d, dev in _devices.items() if _is_open(dev))
    threads = _render_threads()
    stack_down = not (live.active or live.assembling or threads)
    no_session = hue_known and all(a["status"] == "inactive"
                                   for a in hue.values())
    return {
        "ok": stack_down and not open_senders and no_session,
        "drawing_stack_down": stack_down,
        "render_threads": threads,
        "senders_closed": not open_senders,
        "open_senders": open_senders,
        "no_hue_session_open": no_session,
        "hue_areas": {did: a["status"] for did, a in hue.items()},
        "_ours": [did for did, a in hue.items()
                  if a["status"] == "active" and a["ours"]],
    }


async def _retry_open(report: dict) -> None:
    """Ask again for whatever an earlier stand-down could not close. Only a
    session the bridge says is our own is stopped: any other streamer is the
    other engine's."""
    for virtual in _virtuals:
        if virtual.id in report["render_threads"]:
            try:
                virtual.deactivate()
            except Exception:                               # noqa: BLE001
                logger.exception("stand-down: %s still rendering", virtual.id)
    for did in report["open_senders"]:
        try:
            await _devices[did].async_deactivate()
        except Exception:                                   # noqa: BLE001
            logger.exception("stand-down: %s still will not close", did)
    for did in report["_ours"]:
        device = _devices.get(did)
        if device is not None:
            try:
                await asyncio.to_thread(device._blocking_stop_ordered)
            except Exception:                               # noqa: BLE001
                logger.exception("stand-down: %s still streaming", did)


def _strip_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=STRIP_READ_TIMEOUT_S)


async def _strip_is_live(client: httpx.AsyncClient, address: str) -> bool:
    """Is a WLED receiving realtime data? One that does not answer is not
    counted: one unreachable strip must not keep the house from coming back."""
    try:
        return bool((await client.get(f"http://{address}/json/info"))
                    .json().get("live"))
    except Exception as exc:                                # noqa: BLE001
        logger.warning("come-back: could not read %s: %r", address, exc)
        return False


async def _still_written(config_dir) -> list[str]:
    # A lent strip has its own writer by design, and would refuse every
    # come-back while the TV is on.
    from spectra.services.ownership_reconciler import lent_fixtures
    lent = lent_fixtures()
    strips = {did: cfg.get("ip_address")
              for did, cfg in _configured("wled", config_dir).items()
              if did not in lent}
    areas = _configured("hue", config_dir)
    async with _strip_client() as client:
        live_strips = await asyncio.gather(
            *(_strip_is_live(client, ip) for ip in strips.values()))
    hue = await asyncio.gather(*(_hue_status(cfg) for cfg in areas.values()))
    return sorted(
        [did for did, is_live in zip(strips, live_strips) if is_live]
        + [did for did, a in zip(areas, hue) if a["status"] == "active"])


async def other_engine_writing(config_dir) -> list[str]:
    """The lights someone is still writing to, asked of the lights and the Hue
    bridges themselves; [] once all read idle. Only for a moment when this
    process drives nothing, so whatever is streaming is not ours. A strip
    still shows as live for its own timeout after its last frame, so a busy
    answer is asked again until OTHER_ENGINE_SETTLE_S has passed."""
    deadline = time.monotonic() + OTHER_ENGINE_SETTLE_S
    while True:
        busy = await _still_written(config_dir)
        if not busy or time.monotonic() >= deadline:
            return busy
        await asyncio.sleep(OTHER_ENGINE_GAP_S)


async def stand_down(switch: int) -> dict:
    """Record `engine` at `switch`, hold the last picture, stop the drawing
    stack. Raises OwnershipRefused, with nothing changed, for an old counter,
    a handover in flight or a stack still coming up."""
    with handover_svc.standing_down():
        devices = ({d.id: d for d in live.host.devices.values()}
                   if live.host else {})
        virtuals = list(live.host.virtuals.values()) if live.host else []
        handover_svc.yield_to_engine(switch)
        if devices or virtuals:
            _devices.clear()
            _devices.update(devices)
            _virtuals[:] = virtuals
        repeat = not devices
        try:
            await handover_svc.SpectraSide().deactivate(hold_last_frame=True)
        except Exception:                                   # noqa: BLE001
            logger.exception("stand-down: the drawing stack did not stop "
                             "cleanly; the report says what is left")
        report = await _report()
        if repeat and not report["ok"]:
            await _retry_open(report)
            report = await _report()
        del report["_ours"]
        if report["ok"]:
            _devices.clear()
            _virtuals.clear()
        return report
