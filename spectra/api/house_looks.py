"""HOUSE LOOKS — the wire for the look export (spectra/services/house_looks.py
is the binding statement for what a look is and which are kept).

  GET  /api/house/looks   every kept look, in key order, and the export's
                          status (how many, how many the engine holds,
                          any scene or colour set a pool names that is gone)
  POST /api/house/looks   build one look on request:
                            {"scene": "House Star", "color_set": "Calm",
                             "member": "Calm - Evening", "energy": 0.7}
                          scene, colour set and member by id or name;
                          member only (and always) for a colour group.
                          200 with the look; 404 naming an unknown scene,
                          colour set or member; 422 naming a bad energy or
                          a member given to a set / missing for a group.

Neither call lights anything: a look is built by a dry run of the house's
own scene fire and kept, and the engine is sent its copy.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, StrictFloat, StrictInt

from spectra.services import house_looks

router = APIRouter(prefix="/api/house/looks", tags=["house"])


class LookAsk(BaseModel):
    scene: str
    color_set: str
    energy: StrictFloat | StrictInt
    member: Optional[str] = None


@router.get("")
async def get_looks() -> dict:
    return {"status": house_looks.status(),
            "looks": [look.to_dict() for look in house_looks.looks()]}


@router.post("")
async def post_look(ask: LookAsk) -> dict:
    try:
        look = await house_looks.build_look(ask.scene, ask.color_set,
                                            ask.energy, ask.member)
    except house_looks.LookRefused as exc:
        raise HTTPException(404 if exc.missing else 422, str(exc)) from exc
    return look.to_dict()
