"""DEVICE EDIT/CREATE API — the wire for /devices, the page his ask asked
for ("we need a device edit page to edit and create devices... all the
parameters that were tunable in ledfx on one tab, as well as the groupings
and namings"). spectra/services/device_console.py holds the mechanism, the
two write branches and the reasoning; this file is only the wire.

  GET  /api/devices                    every device (type, full config, its
                                       virtuals + their groupings, its
                                       timing offset) PLUS the complete
                                       per-type parameter list read off the
                                       vendored drivers' own schemas, the
                                       category names, and `source`:
                                       "live" (the room is running — edits
                                       reach the fixtures now) or "stored"
                                       (it is not — edits land at the next
                                       activation).
  POST /api/devices                    {type, config} — create a device and
                                       the virtual that renders onto it.
  PUT  /api/devices/{id}               {config} — a PARTIAL config patch.
  PUT  /api/devices/{id}/timing        {timing_offset_ms} — his timing
                                       field. NEGATIVE = fires EARLIER.
  PUT  /api/devices/virtuals/{vid}/categories
                                       {categories} — the groupings, set
                                       wholesale for one virtual.

Every refusal is a 400 carrying the server's own `reason` (and, where it
helps, the legal set) — never a silent drop. A write while the room is
down is reported as `applied: "stored"`, never claimed as live.

TWO SYSTEMS (spectra/services/light_system.py). Every answer carries
`system`: "today" while this process's stores keep the lights' settings,
"new" while the other engine holds the lights. Then the listing is the
engine's own and every save is made in the engine
(device_console.engine_listing / save_on_engine); this process's stores
are left as they were for when today's system takes the lights back.
"""
from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from spectra.engine_port import light_engine
from spectra.engine_port import messages as port
from spectra.services import device_console, light_system

router = APIRouter(prefix="/api/devices", tags=["spectra-devices"])


class CreateDeviceBody(BaseModel):
    type: str
    config: dict


class UpdateDeviceBody(BaseModel):
    config: dict


class TimingBody(BaseModel):
    timing_offset_ms: int


class CategoriesBody(BaseModel):
    categories: list[str]


def _refused(exc: device_console.DeviceOpError) -> JSONResponse:
    return JSONResponse(status_code=400,
                        content={"detail": exc.reason, **exc.extra})


def _on_today(out):
    return {**out, "system": light_system.TODAY} if isinstance(out, dict) else out


async def _save(msg: port.Message, *, now: bool = False):
    # new_holds() and light_engine() each read the ownership record, so a
    # switch between the two reads can label the answer with the system the
    # lights just left. It cannot make two writers: today's write seam reads
    # the record again before each write (fx_seam._require_owner).
    try:
        if light_system.new_holds():
            return await device_console.save_on_engine(light_engine(), msg)
        engine = light_engine()
        return _on_today(engine.apply_now(msg) if now else await engine.apply(msg))
    except device_console.DeviceOpError as exc:
        return _refused(exc)


@router.get("")
async def get_devices():
    try:
        if light_system.new_holds():
            return {**await device_console.engine_listing(light_engine()),
                    "system": light_system.NEW}
        return _on_today(await light_engine().lights())
    except device_console.DeviceOpError as exc:
        return _refused(exc)


@router.post("")
async def post_device(body: CreateDeviceBody):
    return await _save(port.SaveLight(port.plain_copy(body.config), light_type=body.type))


@router.put("/virtuals/{virtual_id}/categories")
async def put_categories(virtual_id: str, body: CategoriesBody):
    return await _save(port.SetGroupCategories(virtual_id, port.plain_copy(body.categories)),
                       now=True)


@router.put("/{device_id}/timing")
async def put_timing(device_id: str, body: TimingBody):
    return await _save(port.SetLightOffset(device_id, body.timing_offset_ms), now=True)


@router.put("/{device_id}")
async def put_device(device_id: str, body: UpdateDeviceBody):
    return await _save(port.SaveLight(port.plain_copy(body.config), light=device_id))
