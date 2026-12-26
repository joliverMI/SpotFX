"""The Live view's House plan (spectra/services/house_plan.py):

  GET  /api/house-plan          — the house map export, the changes made on
                                  the view (each marked waiting or not) and
                                  whether there is anything to undo
  PUT  /api/house-plan/changes  — one press: light id → its wanted place
  POST /api/house-plan/undo     — take the newest press back

The writes touch only the view's own changes file.
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from spectra.services import house_plan

router = APIRouter(prefix="/api", tags=["spectra-house-plan"])


class ChangesBody(BaseModel):
    changes: dict[str, house_plan.Spot] = Field(min_length=1, max_length=house_plan.MAX_CHANGES)


async def _run(fn, *args):
    try:
        return await asyncio.to_thread(fn, *args)
    except house_plan.HousePlanError as exc:
        raise HTTPException(500, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/house-plan")
async def get_plan():
    return await _run(house_plan.current_view)


@router.put("/house-plan/changes")
async def put_changes(body: ChangesBody):
    if any(not key or len(key) > house_plan.MAX_ID_LENGTH for key in body.changes):
        raise HTTPException(422, "a light id is empty or too long")
    return await _run(house_plan.put_changes, body.changes)


@router.post("/house-plan/undo")
async def undo():
    return await _run(house_plan.undo)
