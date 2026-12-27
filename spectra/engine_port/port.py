"""EnginePort: the one interface the music program uses to reach an engine.

One method per request message, each taking that message and answering
with its reply message; two feeds answer with a stream of frames. Nothing
here names an fx type: every argument and every answer is a message from
spectra.engine_port.messages, so an engine in this process
(InProcessEngine), in another process or on another computer can stand
behind the same calls.

`REQUESTS` and `FEEDS` map each request kind to the method that serves it
and the reply kind it answers with; `send()` routes a decoded message to
its method, which is what a transport's receiving end calls.
"""
from __future__ import annotations

from typing import AsyncIterator, Protocol, runtime_checkable

from spectra.engine_port import messages as m


@runtime_checkable
class EnginePort(Protocol):
    # base writes
    async def set_effects(self, msg: m.SetEffects) -> m.WriteResult: ...
    async def move_settings(self, msg: m.MoveSettings) -> m.WriteResult: ...
    async def tell_values(self, msg: m.TellValues) -> m.WriteResult: ...
    async def set_group_config(self, msg: m.SetGroupConfig) -> m.WriteResult: ...
    async def set_group_active(self, msg: m.SetGroupActive) -> m.WriteResult: ...
    async def create_effect(self, msg: m.CreateEffect) -> m.WriteResult: ...
    async def set_output_state(self, msg: m.SetOutputState) -> m.WriteResult: ...
    async def set_level(self, msg: m.SetLevel) -> m.WriteResult: ...
    async def flash(self, msg: m.Flash) -> m.WriteResult: ...
    async def clear_output(self, msg: m.ClearOutput) -> m.WriteResult: ...
    async def set_suspension(self, msg: m.SetSuspension) -> m.WriteResult: ...
    async def set_steady_scale(self, msg: m.SetSteadyScale) -> m.WriteResult: ...
    async def set_pulse_mod(self, msg: m.SetPulseMod) -> m.WriteResult: ...
    async def clear_pulse_mods(self, msg: m.ClearPulseMods) -> m.WriteResult: ...
    async def set_background_fade(self, msg: m.SetBackgroundFade) -> m.WriteResult: ...
    async def set_gain_masks(self, msg: m.SetGainMasks) -> m.WriteResult: ...
    async def now_playing(self, msg: m.NowPlaying) -> m.WriteResult: ...

    # take and release
    async def take(self, msg: m.Take) -> m.OwnershipReply: ...
    async def release(self, msg: m.Release) -> m.ReleaseReply: ...
    async def recover_handover(self, msg: m.RecoverHandover) -> m.OwnershipReply: ...

    # light settings
    async def get_lights(self, msg: m.GetLights) -> m.SettingsResult: ...
    async def save_light(self, msg: m.SaveLight) -> m.SettingsResult: ...
    async def set_light_offset(self, msg: m.SetLightOffset) -> m.SettingsResult: ...
    async def set_group_categories(self, msg: m.SetGroupCategories) -> m.SettingsResult: ...
    async def create_category(self, msg: m.CreateCategory) -> m.SettingsResult: ...
    async def rename_category(self, msg: m.RenameCategory) -> m.SettingsResult: ...
    async def delete_category(self, msg: m.DeleteCategory) -> m.SettingsResult: ...

    # reads
    async def get_catalogue(self, msg: m.GetCatalogue) -> m.Catalogue: ...
    async def get_groups(self, msg: m.GetGroups) -> m.Groups: ...
    async def get_freshness(self, msg: m.GetFreshness) -> m.Freshness: ...
    async def get_status(self, msg: m.GetStatus) -> m.EngineStatus: ...

    # feeds
    def watch_preview(self, msg: m.WatchPreview) -> AsyncIterator[m.PreviewFrame]: ...
    def watch_sound(self, msg: m.WatchSound) -> AsyncIterator[m.SoundFrame]: ...


#: request kind -> (EnginePort method, reply message class)
REQUESTS: dict[str, tuple[str, type[m.Message]]] = {
    m.SetEffects.KIND: ("set_effects", m.WriteResult),
    m.MoveSettings.KIND: ("move_settings", m.WriteResult),
    m.TellValues.KIND: ("tell_values", m.WriteResult),
    m.SetGroupConfig.KIND: ("set_group_config", m.WriteResult),
    m.SetGroupActive.KIND: ("set_group_active", m.WriteResult),
    m.CreateEffect.KIND: ("create_effect", m.WriteResult),
    m.SetOutputState.KIND: ("set_output_state", m.WriteResult),
    m.SetLevel.KIND: ("set_level", m.WriteResult),
    m.Flash.KIND: ("flash", m.WriteResult),
    m.ClearOutput.KIND: ("clear_output", m.WriteResult),
    m.SetSuspension.KIND: ("set_suspension", m.WriteResult),
    m.SetSteadyScale.KIND: ("set_steady_scale", m.WriteResult),
    m.SetPulseMod.KIND: ("set_pulse_mod", m.WriteResult),
    m.ClearPulseMods.KIND: ("clear_pulse_mods", m.WriteResult),
    m.SetBackgroundFade.KIND: ("set_background_fade", m.WriteResult),
    m.SetGainMasks.KIND: ("set_gain_masks", m.WriteResult),
    m.NowPlaying.KIND: ("now_playing", m.WriteResult),
    m.Take.KIND: ("take", m.OwnershipReply),
    m.Release.KIND: ("release", m.ReleaseReply),
    m.RecoverHandover.KIND: ("recover_handover", m.OwnershipReply),
    m.GetLights.KIND: ("get_lights", m.SettingsResult),
    m.SaveLight.KIND: ("save_light", m.SettingsResult),
    m.SetLightOffset.KIND: ("set_light_offset", m.SettingsResult),
    m.SetGroupCategories.KIND: ("set_group_categories", m.SettingsResult),
    m.CreateCategory.KIND: ("create_category", m.SettingsResult),
    m.RenameCategory.KIND: ("rename_category", m.SettingsResult),
    m.DeleteCategory.KIND: ("delete_category", m.SettingsResult),
    m.GetCatalogue.KIND: ("get_catalogue", m.Catalogue),
    m.GetGroups.KIND: ("get_groups", m.Groups),
    m.GetFreshness.KIND: ("get_freshness", m.Freshness),
    m.GetStatus.KIND: ("get_status", m.EngineStatus),
}

#: feed kind -> (EnginePort method, frame message class)
FEEDS: dict[str, tuple[str, type[m.Message]]] = {
    m.WatchPreview.KIND: ("watch_preview", m.PreviewFrame),
    m.WatchSound.KIND: ("watch_sound", m.SoundFrame),
}


async def send(port: EnginePort, msg: m.Message) -> m.Message:
    """Serve one request message on `port` and return its reply, checking
    the reply is the kind the protocol promises."""
    entry = REQUESTS.get(msg.KIND)
    if entry is None:
        raise m.UnknownKind(f"{msg.KIND!r} is not a request (a feed is watched, not sent)")
    method, reply_cls = entry
    reply = await getattr(port, method)(msg)
    if type(reply) is not reply_cls:
        raise TypeError(f"{method} answered {type(reply).__name__}, "
                        f"the protocol promises {reply_cls.__name__}")
    return reply


def watch(port: EnginePort, msg: m.Message) -> AsyncIterator[m.Message]:
    """Open one feed on `port`."""
    entry = FEEDS.get(msg.KIND)
    if entry is None:
        raise m.UnknownKind(f"{msg.KIND!r} is not a feed")
    return getattr(port, entry[0])(msg)
