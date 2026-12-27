"""SPECTRA registry + read-only bridge reads.

  GET /api/registry     — device categories + effect param registry (the
      shared fx/device_model truth, read through the engine port), shaped like spot-effects'
      /effect-params/config so editor logic ports cleanly
  GET /api/color-sets   — read-only Colour Set projection (id/name/kind/
      opt-out) for the Colour Sets tab; the global opt-out TOGGLE goes
      through the spot-effects API from the frontend (its own supported
      surface) — SPECTRA's backend never writes spot-effects storage
"""
from __future__ import annotations

from fastapi import APIRouter

from spectra.engine_port import light_engine
from spectra.engine_port import messages as m
from spectra.services import color_sets

router = APIRouter(prefix="/api", tags=["spectra-registry"])


@router.get("/registry")
async def get_registry():
    catalogue = await light_engine().get_catalogue(m.GetCatalogue())
    cats = {
        name: {
            "id": c["id"],
            "parent_id": c["parent_id"],
            "virtuals": c["groups"],
            # curated names first, then every registered effect whose own
            # device dimension matches this category's — the curated list
            # alone is a hand-maintained shortlist that drifts behind the
            # registry (device_model.category_effect_options's docstring).
            "effects": c["effects"],
        }
        for name, c in catalogue.categories.items()
    }
    effects = {}
    for etype, known in catalogue.effects.items():
        entry = {"params": known["params"]}
        # THE PRE-DROP LOOKS an effect declares (fx/effects/pre_drop.py) —
        # what the Phase tab's per-entry picker offers; absent = none yet
        if known["pre_drop_looks"]:
            entry["pre_drop_looks"] = known["pre_drop_looks"]
        effects[etype] = entry
    from spectra.services import pre_drop_play
    # each pre-drop kind's window bounds and defaults, read off the model
    return {"categories": cats, "effects": effects,
            "pre_drop": pre_drop_play.window_bounds()}


@router.get("/color-sets")
async def get_color_sets():
    return [c.model_dump() for c in color_sets.list_all()]
