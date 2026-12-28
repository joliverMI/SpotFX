"""Stand-down: hand the lights to the other engine and say what is left open;
and, on the way back, check that no Hue area is streamed to; read the strips.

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
from pathlib import Path

from spectra import config
from spectra.engine_port import messages as port_messages
from spectra.services import ambient
from spectra.services import frame_watchdog
from spectra.services import handover as handover_svc
from spectra.services import ownership_reconciler
from spectra.services.live_host import live

logger = logging.getLogger(__name__)

#: A bridge reports a stopped area as inactive a moment after the stop.
HUE_STATUS_READS = 4
HUE_STATUS_GAP_S = 0.5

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


async def other_engine_writing(config_dir) -> list[str]:
    """The Hue areas someone is still streaming to, asked of the bridges. Only
    for a moment when this process drives nothing, so whatever streams is not
    ours. No strip can refuse: one holding its last picture reads live whoever
    sent it. Come-back reports the strips (`strips_before_come_back`)."""
    areas = _configured("hue", config_dir)
    answers = await asyncio.gather(*(_settled_hue_status(cfg)
                                     for cfg in areas.values()))
    return sorted(did for did, a in zip(areas, answers)
                  if a["status"] == "active")


async def stand_down(switch: int) -> dict:
    """Record `engine` at `switch`, hold the last picture, stop the drawing
    stack. Raises OwnershipRefused, with nothing changed, for an old counter,
    a handover in flight or a stack still coming up."""
    with handover_svc.standing_down():
        devices = ({d.id: d for d in live.host.devices.values()}
                   if live.host else {})
        virtuals = list(live.host.virtuals.values()) if live.host else []
        with frame_watchdog.letting_go(port_messages.OWNER_ENGINE):
            handover_svc.yield_to_engine(switch)
            if devices or virtuals:
                _devices.clear()
                _devices.update(devices)
                _virtuals[:] = virtuals
            repeat = not devices
            try:
                await handover_svc.SpectraSide().deactivate(
                    hold_last_frame=True)
            except Exception:                               # noqa: BLE001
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


async def strips_before_come_back(config_dir=None) -> dict:
    """What each configured strip's WLED says just before come-back's take:
    `{"strips": {device id: reading}, "strip_warning": text or None}`.
    Reported, never a refusal.

    A strip LOOKS WRITTEN when it is live and frames are arriving
    (`leds.fps` above 0): Disco Lights sends none while the record names
    `engine`, so someone else is. The opposite proves nothing. Send-on-change
    gives a strip holding one colour no frames while it is driven, and a strip
    holding the last picture stays live for its own realtime timeout. So the
    take goes ahead on the switch's word, and the warning makes that word a
    record. A lent strip is written by its borrower, so it is named with its
    lend."""
    try:
        configured = _configured("wled", config_dir)
    except Exception as exc:                                # noqa: BLE001
        logger.error("come-back: the fx-live config is unreadable, so no "
                     "strip was read: %r", exc)
        return {"strips": {}, "strip_warning": "no strip was read: the "
                "fx-live config is unreadable"}
    addresses = {did: cfg["ip_address"] for did, cfg in configured.items()
                 if cfg.get("ip_address")}
    strips = await ownership_reconciler.strip_readings(addresses)
    lent = ownership_reconciler.lent_fixtures()
    named = []
    for did, reading in sorted(strips.items()):
        reading["looks_written"] = bool(
            reading.get("live") and (reading.get("fps") or 0) > 0)
        if did in lent:
            reading["lent"] = lent[did]
        if reading["looks_written"]:
            named.append(f"{did} ({lent[did]})" if did in lent else did)
    warning = None
    if named:
        verb = "looks" if len(named) == 1 else "look"
        # Worded to stay true on a refusal too: a 409 from the take carries
        # this warning.
        warning = (f"{', '.join(named)} still {verb} written: live, with "
                   "frames arriving while Disco Lights sends none. No strip "
                   "stops the take, which rests on the switch's word that "
                   "the other engine stopped.")
        logger.warning("come-back: %s", warning)
    return {"strips": strips, "strip_warning": warning}
