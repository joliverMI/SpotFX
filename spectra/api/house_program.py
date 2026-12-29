"""THE HOUSE PROGRAM, as the pages reach it (spectra/services/house_program.py
is the client and says what the program answers).

  GET /api/house-program           which system holds the lights, where the
                                   house program and its page are, and the
                                   program's own status when it answers:
                                   {system, address, port, page_url,
                                    reachable, status, error}. The program
                                   is asked only while the new system holds
                                   the lights; on today's system
                                   `reachable` and `status` are null.
  PUT /api/house-program/settings  {"enabled": bool}: the program's own
                                   switch, which the House chip's hold and
                                   double tap flip while the new system
                                   holds the lights. Answers in the shape
                                   PUT /api/house/settings does,
                                   {settings: {enabled}, lighting}, so the
                                   chip reads either the same way; without
                                   `lighting` when the program's answer
                                   carries no status.

/api/house/* stays today's house lighting: Home Assistant calls it, and it
is not this file's to move.
"""
from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from spectra.services import house_program, light_system

router = APIRouter(prefix="/api/house-program", tags=["spectra-house-program"])


class EnabledBody(BaseModel):
    enabled: bool


@router.get("")
async def get_house_program() -> dict:
    system = light_system.holder()
    if system != light_system.NEW:
        # Today's system runs its own house lighting, and the Status page
        # asks every few seconds: the house program, which need not be
        # installed yet, is not asked then.
        return {"system": system, **house_program.summary_for_page(None, None, asked=False)}
    found, error = None, None
    try:
        found = await house_program.read_status()
    except (house_program.Unreachable, house_program.Refused) as exc:
        error = str(exc)
    return {"system": system, **house_program.summary_for_page(found, error)}


@router.put("/settings")
async def put_house_program_settings(body: EnabledBody):
    if not light_system.new_holds():
        # Today's system runs its own house lighting; switching the program
        # then would change nothing anyone sees until the switch, and then
        # surprise them.
        return JSONResponse(status_code=409, content={
            "detail": "today's system holds the lights, so its own house lighting "
                      "is what the House chip switches"})
    try:
        out = await house_program.set_enabled(body.enabled)
    except house_program.Unreachable as exc:
        return JSONResponse(status_code=503, content={"detail": str(exc)})
    except house_program.Refused as exc:
        return JSONResponse(status_code=exc.status, content={"detail": exc.detail})
    lighting = out.get("lighting")
    if not (isinstance(lighting, dict) and "mode" in lighting):
        # Without a status the chip would read an empty one as "no mode is
        # set"; with no `lighting` it reads the program again instead.
        return {"settings": {"enabled": body.enabled}}
    return {"settings": {"enabled": bool(lighting.get("enabled", body.enabled))},
            "lighting": lighting}
