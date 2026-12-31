"""The engine port's messages: plain, versioned, and shaped by the rules
the reviewer of this repository holds every message to.

Intent: the port is "a typed protocol that covers every read and write the
music program, the Light Show and the pages make, as plain versioned
messages: no fx object crosses it" (docs/agents/engine-port.md). The
shape rules come from the review habits collected for this port: a badly
shaped value is refused by name and a yes/no field takes only true or
false; every moment names its clock and a delay becomes a moment in one
place; a reader keeps fields it does not know; each shape has one
definition.
"""
from __future__ import annotations

import json

import numpy as np
import pytest

from spectra.engine_port import messages as m
from spectra.engine_port import port

# One realistic example of every message kind: a scene fire onto the crystal
# with its strip, the told values of a lull, a Light Show steady colour, the
# Devices page's own edits, and the replies they get.
_TIMING = m.Timing(song="spotify:track:4uLU6hMCjMI75M1A2tKUQC",
                   delay_ms=180, scene="STAR", mark="drop-1@96000")
_OWNERSHIP = m.Ownership(owner="spectra", updated_wall_s=1798400000.5)
# House Star in the Calm group wearing its purple member, as the look export
# keeps it.
_STAR, _CALM = "18a7dc94-b968-56fb-9267-e169c3f28036", "77426cff-a1ff-4e7c-8c0a-91028964270b"
_LOOK = m.Look(
    key=m.look_key(_STAR, _CALM, 0.25, "p"),
    version="5d0c3b8a41f2e6c79a1d08e4b3f5a2c6e9d7b1a0f4c8e2d6b9a3f7c1e5d0b4a8",
    scene=_STAR, color_set=_CALM, energy=0.25, member="p",
    writes=[m.GroupWrite("crystal-mapper", "radial",
                         {"edges": 6, "star": 0.3, "spin": 0,
                          "gradient": "linear-gradient(90deg, #ff00b3 21.00%,#0000ff 100.00%)",
                          "background_color": "#ffcf46", "background_brightness": 0.8}),
            m.GroupWrite("single-color-effect", "gradient",
                         {"modulate": True, "modulation_speed": 0.8, "gradient": "#ffd37d"})],
    scene_name="House Star", color_set_name="Calm")
EXAMPLES: dict[str, m.Message] = {
    "set-effects": m.SetEffects(
        writes=[m.GroupWrite("crystal-mapper", "radial",
                             {"gradient": "linear-gradient(90deg, #ff0000 0%, #0000ff 100%)",
                              "brightness": 0.85, "edges": 6}),
                m.GroupWrite("strips", "melt", {"brightness": 0.7})],
        transition_ms=500, program={"name": "shockwave"}, background_fade_s=1.5,
        timing=_TIMING),
    "move-settings": m.MoveSettings("crystal-mapper", "radial",
                                    {"base_rotation": 0.2}, glide_ms=4000),
    "tell-values": m.TellValues("singles", "pulse",
                                {"energy": 0.62, "lull_at_s": 1.25, "lull_s": 3.0},
                                timing=_TIMING),
    "set-group-config": m.SetGroupConfig("crystal-mapper", {"dark_lock": True}),
    "set-group-active": m.SetGroupActive("strips", True, persist=False),
    "create-effect": m.CreateEffect("strips", "singleColor", {"color": "#000000"}),
    "set-output-state": m.SetOutputState(["lamp-1"], "steady",
                                         color=[255, 140, 20], fade_s=2.0),
    "set-level": m.SetLevel(["lamp-1", "strip-2"], 0.4, fade_s=5.0),
    "flash": m.Flash(["strip-2"], [255, 255, 255], 1.0, 0.05, 0.1, 0.4),
    "clear-output": m.ClearOutput(settled_only=True),
    "set-suspension": m.SetSuspension(True, lights=["lamp-1"], groups=["singles"]),
    "set-steady-scale": m.SetSteadyScale({"lamp-1": 0.5}, default=0.8),
    "set-pulse-mod": m.SetPulseMod("singles", 0.3, 0.1, 0.9, fade_s=1.0),
    "clear-pulse-mods": m.ClearPulseMods(groups=["singles"]),
    "set-background-fade": m.SetBackgroundFade(1.0),
    "set-gain-masks": m.SetGainMasks({"strips": [1.0, 0.75, 0.5]}),
    "now-playing": m.NowPlaying(song="spotify:track:4uLU6hMCjMI75M1A2tKUQC", scene="STAR"),
    "write-result": m.WriteResult(ok=True, due_steady_s=5123.25),
    "take": m.Take(groups=["crystal-mapper"], quiet=True),
    "release": m.Release("owner panic release"),
    "recover-handover": m.RecoverHandover(),
    "ownership-reply": m.OwnershipReply(
        ok=False, refusal=m.Refusal("not-armed", "handover not armed"),
        ownership=m.Ownership("handing-over", 1798400000.5, m.HandoverState(
            "released", "spectra", "activating", 1798399990.0))),
    "release-reply": m.ReleaseReply(ok=True, ownership=_OWNERSHIP,
                                    from_owner="spectra", verified=False,
                                    problems=["strip-2: this device may still be lit"],
                                    release_ping={"status": "sent"}),
    "get-lights": m.GetLights(),
    "get-settings": m.GetSettings(),
    "save-light": m.SaveLight({"name": "Strip two", "pixel_count": 150}, light="strip-2"),
    "set-light-offset": m.SetLightOffset("lamp-1", -120),
    "set-group-categories": m.SetGroupCategories("strip-2", ["Strips"]),
    "create-category": m.CreateCategory("Outside", groups=["strip-2"]),
    "rename-category": m.RenameCategory("Outside", "Garden"),
    "delete-category": m.DeleteCategory("Garden"),
    "settings-result": m.SettingsResult(ok=True, result={"status": "applied"}),
    "get-catalogue": m.GetCatalogue(),
    "catalogue": m.Catalogue(
        categories={"Matrix": {"id": "cat-matrix", "groups": ["crystal-mapper"]}},
        effects={"radial": {"params": {"edges": {"min": 3, "max": 12}}}},
        effect_sets={"PHASE_EFFECTS": ["blackhole", "radial"]},
        all_groups=["crystal-mapper", "strips"]),
    "get-groups": m.GetGroups(["crystal-mapper"]),
    "groups": m.Groups(ok=True, groups={"crystal-mapper": {"effect": {"type": "radial"}}}),
    "get-freshness": m.GetFreshness(2.0),
    "freshness": m.Freshness(live=True, fresh=False, stale_after_s=2.0,
                             groups={"strips": {"active": True, "fresh": False}},
                             stall={"stale": [{"virtual_id": "strips"}]}),
    "get-status": m.GetStatus(),
    "engine-status": m.EngineStatus(
        ownership=_OWNERSHIP, live=True, starting=False, scope=None,
        audio={"state": "listening", "listeners": []}, output={}, withheld={},
        suspended=False, suspended_lights=None, pulse_mods={},
        light_delays_ms={"lamp-1": 0}, background_fade_s=1.0,
        gain_masks={"masked_virtuals": [], "lengths": {},
                    "skipped_length_mismatch": 0, "last_mismatch": None},
        write_seam={"type_switches_landed": 0, "last_type_switch": None,
                    "out_of_scope_skipped": 0, "first_effects_set": 0},
        activation=None,
        song=None, scene=None, planned_writes=0, recent_refusals=(),
        base={"holder": "music", "turn": 7, "on_the_lights": "music",
              "offers": {"music": 2.4, "house": 11.0}, "frame_caps": {}}),
    # The music program taking the lights for a song and letting them go.
    "offer-base": m.OfferBase("music", 3.0),
    "renew-base": m.RenewBase("music"),
    "drop-base": m.DropBase("music"),
    "watch-turn": m.WatchTurn("music"),
    "base-turn": m.BaseTurn(ok=True, show="music", yours=True, holder="music", turn=7,
                            lease_s=3.0),
    "set-frame-caps": m.SetFrameCaps({"porch-rail": 20.0}),
    # A flare preview holding the strip and one Hue bulb while no song plays.
    "open-hold": m.OpenHold("preview", ["strip-2", "hue-area/lamp-1"], seconds=180.0,
                            lease_s=15.0),
    "renew-hold": m.RenewHold("5f1c2a9e0b7d"),
    "draw-hold": m.DrawHold("5f1c2a9e0b7d", {"strip-2": [[255, 64, 0], [216.75, 54.4, 0]],
                                             "hue-area/lamp-1": [[0, 0, 0]]}),
    "end-hold": m.EndHold("5f1c2a9e0b7d"),
    "get-hold": m.GetHold(),
    "hold-result": m.HoldResult(ok=True, result={
        "held": True, "hold": "5f1c2a9e0b7d", "holder": "preview",
        "lights": ["strip-2", "hue-area/lamp-1"], "ends_in_s": 172.4,
        "lapses_in_s": 14.2, "warnings": [], "sent_steady_s": 5123.4}),
    "keep-looks": m.KeepLooks(looks=[_LOOK], drop=[m.look_key(_STAR, "p", 0.25)]),
    "looks-held": m.LooksHeld(ok=True, versions={_LOOK.key: _LOOK.version}),
    "get-looks": m.GetLooks(keys=[_LOOK.key]),
    "looks": m.Looks(looks=[_LOOK]),
    "watch-preview": m.WatchPreview(["crystal-mapper"]),
    "preview-frame": m.PreviewFrame("strips", 1, 2, "AAAA////", 5123.0),
    "watch-sound": m.WatchSound(),
    "sound-frame": m.SoundFrame(5123.0, -31.5, 512),
}


def test_every_message_kind_survives_json_unchanged():
    assert set(EXAMPLES) == set(m.KINDS)
    for kind, msg in EXAMPLES.items():
        text = m.encode(msg)
        assert json.loads(text)["v"] == m.PROTOCOL_VERSION
        assert m.decode(text) == msg, kind


def test_the_port_serves_every_request_and_feed_kind():
    served = set(port.REQUESTS) | set(port.FEEDS)
    answers = {reply.KIND for _, reply in [*port.REQUESTS.values(), *port.FEEDS.values()]}
    assert served | answers == set(m.KINDS)
    assert not served & answers
    for method, _ in [*port.REQUESTS.values(), *port.FEEDS.values()]:
        assert callable(getattr(port.EnginePort, method)), method


def test_an_fx_object_or_a_numpy_number_is_refused_by_name():
    from fx import device_output
    with pytest.raises(m.MessageError, match=r"GroupWrite\.config\.brightness"):
        m.GroupWrite("crystal-mapper", "radial", {"brightness": np.float64(0.85)})
    with pytest.raises(m.MessageError, match=r"Groups\.groups\.strips.*Target"):
        m.Groups(ok=True, groups={"strips": device_output.Target()})
    with pytest.raises(m.MessageError, match=r"TellValues\.values\.curve"):
        m.TellValues("singles", "pulse", {"curve": np.zeros(4)})


def test_a_yes_no_field_takes_only_true_or_false():
    with pytest.raises(m.MessageError, match=r"SetEffects\.cut"):
        m.SetEffects(writes=[m.GroupWrite("strips", "melt", {})], cut=1)
    wire = EXAMPLES["take"].to_dict()
    wire["quiet"] = "true"
    with pytest.raises(m.MessageError, match=r"Take\.quiet"):
        m.decode(wire)


def test_another_version_or_an_unknown_kind_is_refused():
    wire = EXAMPLES["set-level"].to_dict()
    with pytest.raises(m.WrongVersion):
        m.decode({**wire, "v": m.PROTOCOL_VERSION + 1})
    with pytest.raises(m.UnknownKind):
        m.decode({**wire, "kind": "set-brightness"})


def test_a_reader_keeps_fields_it_does_not_know_and_sends_them_back():
    wire = EXAMPLES["set-level"].to_dict()
    wire["curve"] = "ease-in"
    read = m.decode(wire)
    assert read.extra == {"curve": "ease-in"}
    assert read.to_dict() == wire


def test_a_message_does_not_change_when_its_sender_changes_its_own_dict():
    config = {"brightness": 0.85, "gradient_stops": [0.0, 1.0]}
    write = m.GroupWrite("crystal-mapper", "radial", config)
    config["brightness"] = 0.1
    config["gradient_stops"].append(0.5)
    assert write.config == {"brightness": 0.85, "gradient_stops": [0.0, 1.0]}


def test_a_delay_becomes_a_moment_on_the_steady_clock_in_one_place():
    received = 5123.0
    assert m.Timing(song="a", delay_ms=250).due_steady_s(received) == 5123.25
    assert m.Timing(song="a", at_steady_s=5200.5).due_steady_s(received) == 5200.5
    with pytest.raises(m.MessageError, match="exactly one"):
        m.Timing(song="a", at_steady_s=5200.5, delay_ms=250)
    with pytest.raises(m.MessageError, match="exactly one"):
        m.Timing(song="a")
    with pytest.raises(m.MessageError, match=r"Timing\.delay_ms"):
        m.Timing(song="a", delay_ms=-10)


def test_output_states_are_the_engines_own():
    from fx import device_output
    assert m.OUTPUT_STATES == device_output.STATES
    assert m.MAX_LEVEL == device_output.MAX_LEVEL


def test_a_look_is_named_by_its_key_and_kept_once():
    wire = _LOOK.to_dict()
    with pytest.raises(m.MessageError, match=r"Look\.key"):
        m.Look.from_dict({**wire, "member": "g"})
    with pytest.raises(m.MessageError, match=r"Look\.energy"):
        m.Look.from_dict({**wire, "energy": 1.25, "key": m.look_key(_STAR, _CALM, 1.25, "p")})
    with pytest.raises(m.MessageError, match=r"KeepLooks\.looks"):
        m.KeepLooks(looks=[_LOOK, _LOOK])
    with pytest.raises(m.MessageError, match=r"KeepLooks\.drop"):
        m.KeepLooks(looks=[_LOOK], drop=[_LOOK.key])
    with pytest.raises(m.MessageError, match=r"KeepLooks\.drop"):
        m.KeepLooks(looks=[_LOOK], drop=[m.look_key(_STAR, "p", 0.25)], whole=True)
    # 0.25 and 0.2500000001 are the same look
    assert m.look_key(_STAR, _CALM, 0.2500000001, "p") == _LOOK.key
    assert _LOOK.set_effects(5000) == m.SetEffects(writes=_LOOK.writes, transition_ms=5000)
