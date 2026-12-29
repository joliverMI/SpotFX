"""What the music program last told the lights, kept on its own side.

An engine with base shows gives the lights to one show at a time and starts
each turn from nothing the last holder left. So the music program sends its
whole state when its turn starts, and a write made outside its turn is kept
here and shown then (it is answered "not shown", never dropped).

`note()` takes every untimed base write, sent or kept. `messages()` is the
whole state as writes, in the order a scene fire sends them: group configs,
then effects, then the values told to those effects in a write of their
own (an effect born holding a charge, lull or drop never starts it), then
the per-light and whole-room settings. A flash and a planned write are of
their moment and are not kept.
"""
from __future__ import annotations

import copy
import dataclasses
from typing import Any, Optional

from spectra.engine_port import messages as m


class ShowState:
    def __init__(self) -> None:
        self.playing: Optional[m.NowPlaying] = None
        self._effects: dict[str, tuple[str, dict]] = {}
        self._told: dict[str, tuple[str, dict]] = {}
        self._group_config: dict[str, dict] = {}
        self._group_active: dict[str, m.SetGroupActive] = {}
        self._output: dict[str, m.SetOutputState] = {}
        self._level: dict[str, m.SetLevel] = {}
        self._pulse: dict[str, m.SetPulseMod] = {}
        # SetSuspension leaves a half alone when `outputs` or `pulses` is
        # false, and the Light Show sends the two halves as two messages:
        # the last message of each half is kept.
        self._suspended_outputs: Optional[m.SetSuspension] = None
        self._suspended_pulses: Optional[m.SetSuspension] = None
        self._steady: Optional[m.SetSteadyScale] = None
        self._fade: Optional[m.SetBackgroundFade] = None
        self._masks: Optional[m.SetGainMasks] = None

    def _effect(self, group: str, effect_type: str, config: dict) -> None:
        held = self._effects.get(group)
        told = self._told.get(group)
        if told is not None:
            if told[0] != effect_type:
                del self._told[group]
            else:
                for key in config:
                    told[1].pop(key, None)
        if held is not None and held[0] == effect_type:
            # The same effect keeps the settings the write does not name.
            config = {**held[1], **copy.deepcopy(config)}
        else:
            config = copy.deepcopy(config)
        self._effects[group] = (effect_type, config)

    def _tell(self, group: str, effect_type: str, values: dict) -> None:
        told = self._told.get(group)
        if told is None or told[0] != effect_type:
            told = self._told[group] = (effect_type, {})
        told[1].update(copy.deepcopy(values))

    def note(self, msg: m.Message) -> None:
        if getattr(msg, "timing", None) is not None:
            return
        if isinstance(msg, m.NowPlaying):
            self.playing = msg
        elif isinstance(msg, m.SetEffects):
            for write in msg.writes:
                self._effect(write.group, write.effect_type, write.config)
        elif isinstance(msg, m.CreateEffect):
            self._effects.pop(msg.group, None)
            self._effect(msg.group, msg.effect_type, msg.config)
        elif isinstance(msg, m.MoveSettings):
            self._tell(msg.group, msg.effect_type, msg.params)
        elif isinstance(msg, m.TellValues):
            self._tell(msg.group, msg.effect_type, msg.values)
        elif isinstance(msg, m.SetGroupConfig):
            self._group_config.setdefault(msg.group, {}).update(copy.deepcopy(msg.patch))
        elif isinstance(msg, m.SetGroupActive):
            self._group_active[msg.group] = msg
        elif isinstance(msg, m.SetOutputState):
            for light in msg.lights:
                self._output[light] = m.SetOutputState(
                    lights=(light,), state=msg.state, color=msg.color)
        elif isinstance(msg, m.SetLevel):
            for light in msg.lights:
                self._level[light] = m.SetLevel(lights=(light,), level=msg.level)
        elif isinstance(msg, m.ClearOutput):
            if msg.lights is not None:
                for light in msg.lights:
                    self._output.pop(light, None)
                    self._level.pop(light, None)
            elif not msg.settled_only:
                self._output.clear()
                self._level.clear()
        elif isinstance(msg, m.SetPulseMod):
            self._pulse[msg.group] = msg
        elif isinstance(msg, m.ClearPulseMods):
            if msg.groups is not None:
                for group in msg.groups:
                    self._pulse.pop(group, None)
            elif not msg.settled_only:
                self._pulse.clear()
        elif isinstance(msg, m.SetSuspension):
            if msg.outputs:
                self._suspended_outputs = msg
            if msg.pulses:
                self._suspended_pulses = msg
        elif isinstance(msg, m.SetSteadyScale):
            self._steady = msg
        elif isinstance(msg, m.SetBackgroundFade):
            self._fade = msg
        elif isinstance(msg, m.SetGainMasks):
            self._masks = msg

    def messages(self) -> list[m.Message]:
        out: list[Any] = []
        if self.playing is not None:
            out.append(self.playing)
        if self._fade is not None:
            out.append(self._fade)
        out += [m.SetGroupConfig(group, copy.deepcopy(patch))
                for group, patch in self._group_config.items()]
        if self._effects:
            out.append(m.SetEffects(writes=tuple(
                m.GroupWrite(group, effect_type, copy.deepcopy(config))
                for group, (effect_type, config) in self._effects.items())))
        out += [m.TellValues(group, effect_type, copy.deepcopy(values))
                for group, (effect_type, values) in self._told.items() if values]
        out += list(self._group_active.values())
        if self._masks is not None:
            out.append(self._masks)
        out += list(self._pulse.values())
        if self._steady is not None:
            out.append(self._steady)
        out += list(self._output.values())
        out += list(self._level.values())
        outputs, pulses = self._suspended_outputs, self._suspended_pulses
        if outputs is not None and outputs is pulses:
            out.append(outputs)
        else:
            if outputs is not None:
                out.append(dataclasses.replace(outputs, pulses=False))
            if pulses is not None:
                out.append(dataclasses.replace(pulses, outputs=False))
        return out

    def summary(self) -> dict:
        return {"effects": {group: effect_type
                            for group, (effect_type, _) in self._effects.items()},
                "lights_held": sorted(set(self._output) | set(self._level)),
                "song": None if self.playing is None else self.playing.song,
                "scene": None if self.playing is None else self.playing.scene}
