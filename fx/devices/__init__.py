import asyncio
import collections
import logging
import socket
import threading
from abc import abstractmethod
from functools import cached_property, partial

import numpy as np
import serial
import serial.tools.list_ports
import voluptuous as vol
from sacn.sending.sender_socket_base import DEFAULT_PORT

from fx import device_output
from fx.config import save_config
from fx.events import (
    DeviceCreatedEvent,
    DevicesUpdatedEvent,
    DeviceUpdateEvent,
    Event,
)
from fx.utils import (
    AVAILABLE_FPS,
    WLED,
    BaseRegistry,
    RegistryLoader,
    async_fire_and_forget,
    clean_ip,
    generate_id,
    get_icon_name,
    is_gap_device,
    resolve_destination,
    wled_support_DDP,
)

_LOGGER = logging.getLogger(__name__)


def fps_validator(value):
    if not isinstance(value, int):
        raise ValueError("fps must be an integer")
    return next(
        (f for f in AVAILABLE_FPS.keys() if f >= value),
        list(AVAILABLE_FPS.keys())[-1],
    )


@BaseRegistry.no_registration
class Device(BaseRegistry):
    @staticmethod
    @property
    def CONFIG_SCHEMA():
        return vol.Schema(
            {
                vol.Required(
                    "name", description="Friendly name for the device"
                ): str,
                vol.Optional(
                    "icon_name",
                    description="https://material-ui.com/components/material-icons/",
                    default="mdi:led-strip",
                ): str,
                vol.Optional(
                    "center_offset",
                    description="Number of pixels from the perceived center of the device",
                    default=0,
                ): int,
                # SpotFX deviation (the star improve plan, 2026-11-12, his
                # "make the TV work more radially, like the sconces"): an
                # optional per-LED lookup — physical LED i shows effect
                # pixel pixel_map[i]. Built once from the fixture's real
                # geometry (scripts/tv_ring_pixel_map.py: his TV strip's
                # 560 LEDs by their ANGLE about the screen centre), it
                # applies to EVERY effect the device shows. Empty = today's
                # one-to-one order. Applied after center_offset in
                # assemble_frame; a map of the wrong length is ignored (and
                # logged once) rather than crashing the flush.
                vol.Optional(
                    "pixel_map",
                    description=(
                        "Per-LED lookup: physical LED i shows effect pixel "
                        "pixel_map[i]. Empty = one-to-one."
                    ),
                    default=[],
                ): [int],
                vol.Optional(
                    "refresh_rate",
                    description="Target rate that pixels are sent to the device",
                    default=next(
                        (f for f in AVAILABLE_FPS if f >= 60),
                        list(AVAILABLE_FPS)[-1],
                    ),
                ): fps_validator,
            }
        )

    _active = False
    # SpotFX deviation #35: STICKY, per-object, never reset — "did anything
    # ever try to stream to this fixture during THIS stack's life". Device
    # objects are built fresh by every FxHost, so it is session-scoped by
    # construction and needs no clearing. See the read-only `ever_activated`
    # property below for the one question it answers.
    _ever_activated = False
    # SpotFX deviation #45: HOLD THE LAST PICTURE. Set by FxHost.shutdown(
    # release_realtime=False) — a planned restart while house lighting
    # drives the room, or a stand-down — so a driver's teardown does not tell
    # the fixture to let go (WLED's {"live": false}). The fixture keeps its
    # last frame for its own realtime timeout, or until its next writer.
    _hold_last_frame = False

    def __init__(self, ledfx, config):
        self._ledfx = ledfx
        self._config = config
        self._segments = []
        self._pixels = None
        self._silence_start = None
        self._device_type = ""
        self._online = True
        self._ever_activated = False
        self.lock = threading.Lock()

    def __del__(self):
        if self._active:
            self.deactivate()

    def update_config(self, config):
        with self.lock:
            # TODO: Sync locks to ensure everything is thread safe
            # self.lock has been added, but is not used presently outside of
            # artnet
            if self._config is not None:
                config = {**self._config, **config}

            validated_config = type(self).schema()(config)
            self._config = validated_config

            # SpotFX deviation (live-resize-fix, 2026-12-06): a device's
            # pixel_count can change on an already-active device (growing
            # or shrinking a physical strip, e.g. a WLED run gaining a
            # second string). self._pixels is otherwise only (re)sized in
            # activate(), which is never called again while the device is
            # already active — so without this, it stays the OLD size
            # forever. That silently drops every write to it once the new
            # length is live (the shape guard in update_pixels skips
            # mismatched writes) and, worse, crashes outright the moment
            # anything assigns a NEW-length array into it directly (e.g.
            # clear_virtual_segments' flush_on_deactivate zeroing, right
            # below in this same call, once the segments catch up to the
            # new length): "could not broadcast input array from shape
            # (new,3) into shape (old,3)". Resize HERE, before segments or
            # effects are touched, so the buffer already matches by the
            # time anything below needs it — the resize then applies
            # cleanly, live, with no restart. Existing pixels are kept
            # (truncated or zero-padded) rather than cleared, so a shrink
            # doesn't blank the strip for no reason.
            if self._active and self._pixels is not None:
                try:
                    new_pixel_count = self.pixel_count
                except (KeyError, TypeError, ValueError):
                    new_pixel_count = None
                if (
                    new_pixel_count is not None
                    and new_pixel_count != self._pixels.shape[0]
                ):
                    resized_pixels = np.zeros((new_pixel_count, 3))
                    kept = min(self._pixels.shape[0], new_pixel_count)
                    resized_pixels[:kept] = self._pixels[:kept]
                    self._pixels = resized_pixels

            # Iterate all the base classes and check to see if there is a custom
            # implementation of config updates. If to notify the base class.
            valid_classes = list(type(self).__bases__)
            valid_classes.append(type(self))
            for base in valid_classes:
                if hasattr(base, "config_updated"):
                    if base.config_updated != super(base, base).config_updated:
                        base.config_updated(self, validated_config)

            _LOGGER.info(
                "Device %s config updated to %s.", self.name, validated_config
            )

            for virtual_id in self._ledfx.virtuals:
                virtual = self._ledfx.virtuals.get(virtual_id)
                if virtual.is_device == self.id:
                    segments = [[self.id, 0, self.pixel_count - 1, False]]
                    virtual.update_segments(segments)
                    virtual.invalidate_cached_props()

            for virtual in self._virtuals_objs:
                virtual.deactivate_segments()
                virtual.activate_segments(virtual._segments)

    def config_updated(self, config):
        """
        to be reimplemented by child classes
        """
        pass

    @property
    def pixel_count(self):
        return int(self._config["pixel_count"])

    def is_active(self):
        return self._active

    @property
    def ever_activated(self) -> bool:
        """Whether this device was EVER activated during this host's life
        (SpotFX deviation #35, SpotFX-authored accessor — not a fork API).

        `is_active()` is a question about right now; this is a question
        about the whole session, and they answer different things. A
        fixture activated and later stood down (a capture run's substitute
        put back to sleep, a virtual deactivated mid-run) is no longer
        active but HAS been streamed to, so it may be holding a frame of
        ours — which is exactly what the release fade has to know before
        deciding whether it owes that fixture a "let go".

        Sticky and never cleared: `deactivate()` deliberately leaves it
        True."""
        return self._ever_activated

    def is_online(self):
        return self._online

    def update_pixels(self, virtual_id, data):
        # update each segment from this virtual
        if not self._active:
            _LOGGER.warning(
                "Cannot update pixels of inactive device %s", self.name
            )
            return

        for item in data:
            if len(item) == 2:
                # New scatter mode: (pixels, dst_indices)
                pixels, dst_indices = item
                if pixels.shape[0] != 0:
                    try:
                        self._pixels[dst_indices] = pixels
                    except (IndexError, ValueError, TypeError) as e:
                        _LOGGER.warning(
                            "Device %s: scatter assignment failed - "
                            "dst_indices shape: %s, "
                            "pixels shape: %s, error: %s",
                            self.name,
                            np.shape(dst_indices),
                            pixels.shape,
                            e,
                        )
            else:
                # Legacy range mode: (pixels, start, end)
                pixels, start, end = item
                # protect against an empty race condition
                if pixels.shape[0] != 0:
                    if np.shape(pixels) == (3,) or np.shape(
                        self._pixels[start : end + 1]
                    ) == np.shape(pixels):
                        self._pixels[start : end + 1] = pixels

        # Only the priority virtual should flush to prevent multiple virtuals
        # from fighting over the device buffer
        if self.priority_virtual:
            if virtual_id == self.priority_virtual.id:
                # SpotFX deviation #44: a WITHHELD fixture (lent to another
                # controller, or switched off) gets NO frame — no transport
                # write, no update event. One truthiness check when nothing
                # is withheld. Frames already held for timing are dropped so
                # a stale picture cannot leak out on the way back.
                if device_output.is_withheld(self.id):
                    if self._timing_buffer:
                        self._timing_buffer.clear()
                    # #48: the fixture was not shown this picture — the
                    # first frame after withholding always goes out.
                    self._sent_q = None
                    return
                # Priority virtual flushes after all virtuals have updated their pixels
                frame = self.assemble_frame()
                # SpotFX deviation #41: per-device output control (the Light
                # Show's Dark/Steady/Freeze/Level/Flash). With no target set
                # anywhere this returns `frame` itself — one dict check.
                frame = device_output.apply(self.id, frame)
                # SpotFX deviation: the ONE per-device timing-equalization
                # seam. With no offsets set (the shipped default) this is
                # the two lines it replaced, in the same order — see
                # _flush_timed.
                self._flush_timed(frame)
        else:
            _LOGGER.warning(
                "Flush skipped as %s has no priority_virtual", self.id
            )

    # ── SpotFX: per-device timing equalization (the ONE application
    #    point; fx/device_timing.py holds the arithmetic and the sign law)
    #
    # THIS IS THE DEVICE FLUSH LAYER, and it is the only place a frame
    # leaves the render pipeline for a transport: update_pixels() above is
    # the sole caller of self.flush() on the live path, and every vendored
    # driver's flush() is reached through it —
    #   HueDevice.flush        (fx/devices/hue.py)   the entertainment
    #                          DTLS stream's per-frame send
    #   WLEDDevice.flush       (fx/devices/wled.py)  delegates to its DDP or
    #                          UDP subdevice's own flush (ddp.py / udp.py)
    #   DDPDevice.flush / UDPDevice.flush / E131Device.flush / DummyDevice.flush
    # so one seam here covers every device type, Hue and WLED alike.
    #
    # (E131Device.deactivate() calls self.flush() directly with a blackout
    # frame — deliberately NOT routed through here: a teardown blackout must
    # land immediately, not be held behind a delay on a device that is about
    # to stop.)
    _timing_buffer = None       # deque[(due_monotonic_s, frame_copy)]
    _timing_delay_s = 0.0
    # SpotFX deviation #48 (send on change): the last frame actually sent,
    # quantised as the DDP transport quantises it, and when; plus counters a
    # status surface reads (frames handed to the transport / skipped as
    # unchanged). Touched only by this device's own render thread.
    _sent_q = None
    _sent_at = 0.0
    _frames_sent = 0
    _frames_skipped = 0

    def _emit_frame(self, frame):
        """Hand one frame to the transport and announce it. With
        send-on-change off (the shipped state) this is exactly the two
        statements update_pixels ran inline before the timing seam existed,
        in the same order, plus a counter. With it on (fx/device_output.py,
        SEND ON CHANGE), a frame byte-identical to the last one sent is
        skipped — no transport write, no update event — until the
        keep-alive is due."""
        if device_output.halted():
            return
        keepalive = device_output.send_on_change_s(self.id)
        if (keepalive is not None and getattr(self, "type", None)
                not in device_output.SEND_ALWAYS_TYPES):
            quantised = np.asarray(frame).astype(np.uint8)
            now = device_output.now()
            last = self._sent_q
            if (last is not None and last.shape == quantised.shape
                    and now - self._sent_at < keepalive
                    and np.array_equal(last, quantised)):
                self._frames_skipped += 1
                return
            self._sent_q = quantised
            self._sent_at = now
        elif self._sent_q is not None:
            self._sent_q = None
        self._frames_sent += 1
        self.flush(frame)
        self._ledfx.events.fire_event(DeviceUpdateEvent(self.id, frame))

    def _flush_timed(self, frame):
        """Release `frame` to the transport now, or hold it back by this
        device's equalization delay.

        The delay is read LIVE from fx.device_timing on every frame, so an
        edit through the device page takes effect on the next rendered
        frame with nothing to restart. With no offsets authored anywhere —
        the shipped default, and the state every existing installation is
        in — delay_s() short-circuits on an empty map and this is a dict
        check plus the two statements of _emit_frame: byte-identical
        pacing, asserted in tests/test_device_timing_landing.py.

        Held frames are released on the ARRIVAL of a later frame, not by a
        timer: the render loop flushes continuously at the virtual's own
        refresh rate, so the release granularity is one frame interval —
        the light's own granularity — and no thread is introduced into the
        write path. A CHANGED delay drains everything already held first,
        so held frames can never be reordered by an edit.
        """
        from fx import device_timing

        delay = device_timing.delay_s(self.id)
        buffer = self._timing_buffer
        if delay <= 0.0 and not buffer:
            self._timing_delay_s = 0.0
            self._emit_frame(frame)
            return

        if buffer is None:
            buffer = self._timing_buffer = collections.deque()
        if delay != self._timing_delay_s:
            # A CHANGED delay drains everything already held first, so held
            # frames can never be reordered by an edit — as ONE frame, for
            # the reason _release_due gives: the drained frames are all
            # past their landing time and the newest is the one in step.
            if buffer:
                newest = None
                while buffer:
                    newest = buffer.popleft()[1]
                self._emit_frame(newest)
            self._timing_delay_s = delay
        if delay <= 0.0:
            self._emit_frame(frame)
            return

        now = device_timing.now()
        # assemble_frame() may hand back self._pixels itself, which the next
        # update_pixels overwrites in place — a held frame must be a copy.
        buffer.append((now + delay, np.array(frame, copy=True)))
        self._release_due(buffer, now)

    @staticmethod
    def _release_due_count(buffer, now, max_held: int) -> int:
        """How many held frames this arrival releases: every frame whose
        landing time has passed, and enough of the oldest to keep the queue
        under `max_held` whatever the delay (device_timing's own overflow
        rule — the delay degrades, the stream never stalls)."""
        due = 0
        n = len(buffer)
        while due < n and buffer[due][0] <= now:
            due += 1
        return max(due, n - max_held)

    def _release_due(self, buffer, now) -> None:
        """Release what this arrival has made due — AS ONE FRAME.

        ONLY THE NEWEST DUE FRAME IS SHOWN, the earlier ones dropped. In
        steady state at any rate exactly one frame is due per arrival, so
        this is the single `_emit_frame` the loop above always was, and the
        pacing is byte-identical (tests/test_device_timing_landing.py).

        It differs only where several frames come due at once, which is
        what a CHANGE OF THE VIRTUAL'S FRAME RATE does: a house mode's
        resting cap takes his single-pixel strips from ~49 fps to 10 and
        the TV backlight's virtual from 30 to 20, and the frames already
        held for this device's delay (97 ms on the porch rail, 75 ms on the
        TV backlight) all become due on the next, now much later, arrival.
        Flushing that backlog back-to-back puts ~100 ms of motion on the
        fixture in one burst — the flicker the Admiral saw on the 1D strips
        every time house lighting went on (2026-11-29). Their landing times
        have passed either way; the newest is the one closest to now, so it
        is the one that keeps the fixture in step, and the superseded ones
        are not worth a burst.
        """
        from fx import device_timing

        due = self._release_due_count(buffer, now, device_timing.MAX_BUFFERED_FRAMES)
        if due <= 0:
            return
        newest = None
        for _ in range(due):
            newest = buffer.popleft()[1]
        self._emit_frame(newest)

    def assemble_frame(self):
        """
        Assembles the frame to be flushed. Currently this will just return
        the active channels pixels, but will eventually handle things like
        merging multiple segments segments and alpha blending channels
        """
        frame = self._pixels

        if self._config["center_offset"]:
            frame = np.roll(frame, self._config["center_offset"], axis=0)
        pixel_map = self._config.get("pixel_map") or []
        if pixel_map and frame is not None:
            frame = self._apply_pixel_map(frame, pixel_map)
        return frame

    def _apply_pixel_map(self, frame, pixel_map):
        """The per-LED lookup (CONFIG_SCHEMA `pixel_map`): LED i <- effect
        pixel pixel_map[i]. The index array is built once per config and
        validated against the frame length; a bad map leaves the frame as
        it is (one warning, never a crash in the flush)."""
        n = frame.shape[0]
        cached = getattr(self, "_pixel_map_idx", None)
        if cached is None or cached[0] is not pixel_map or cached[1] != n:
            idx = None
            if len(pixel_map) == n and all(0 <= int(i) < n for i in pixel_map):
                idx = np.asarray(pixel_map, dtype=np.intp)
            elif not getattr(self, "_pixel_map_warned", False):
                self._pixel_map_warned = True
                _LOGGER.warning(
                    "Device %s: pixel_map has %d entries for %d pixels "
                    "(or an index out of range) — ignored",
                    self.name, len(pixel_map), n,
                )
            cached = (pixel_map, n, idx)
            self._pixel_map_idx = cached
        idx = cached[2]
        return frame if idx is None else frame[idx]

    def activate(self):
        self._pixels = np.zeros((self.pixel_count, 3))
        self._sent_q = None             # #48: a fresh activation sends at once
        self._active = True
        # SpotFX deviation #35. Set HERE, at the base, so every driver
        # inherits it from its own super().activate() — and set BEFORE any
        # driver's transport work, deliberately: the question is "may this
        # fixture be holding a frame of ours", and an activation that
        # started and then failed its handshake is still a yes. Erring
        # toward "we touched it" is the fail-safe direction for the one
        # caller (spectra/services/release_fade.py) that reads it.
        self._ever_activated = True
        self._teardown_dispatched = False

    def deactivate(self):
        self._pixels = None
        self._active = False
        # self.flush(np.zeros((self.pixel_count, 3)))

    # Guards Hue/WLED's deactivate() against re-dispatching the same
    # device-stop coroutine when several code paths each try to deactivate
    # the same device within one teardown (a virtual's check_and_deactivate_
    # devices, the vendored LEDFX_SHUTDOWN listener, FxHost's own explicit
    # pass) — unlike _active, this doesn't require the device to have been
    # activated first, since deactivate() (e.g. the panic-release path) must
    # always attempt the stop/release regardless of _active. Reset by
    # activate().
    _teardown_dispatched = False

    # Set by _dispatch_teardown_task() when deactivate() fires an unawaited
    # device-stop coroutine (Hue's bridge action:stop, WLED's {"live": false}
    # release) that a later async_deactivate() must wait for. None means
    # nothing is pending — the common case for most device types.
    _pending_teardown_task = None

    async def async_deactivate(self):
        """Deactivate and, if deactivate() (called just now, or by an
        earlier caller — Hue/WLED guard against re-dispatching within one
        teardown via _teardown_dispatched) dispatched a device-stop
        coroutine via _dispatch_teardown_task(), block until it has
        actually run. Default: same as deactivate() — most devices have no
        such pending I/O.

        FxHost.shutdown() awaits this (instead of calling deactivate()
        directly) before tearing down the thread executor those coroutines
        need to run in — see fx/VENDOR.md, "Hue entertainment-stream stop
        dropped at teardown". Tracking the dispatched task on the instance
        (rather than assuming THIS call is the one that dispatches it)
        means it's still delivered no matter which of several deactivate()
        callers (a virtual's check_and_deactivate_devices, the vendored
        LEDFX_SHUTDOWN listener, FxHost's own explicit pass) got there
        first."""
        self.deactivate()
        if self._pending_teardown_task is None:
            # deactivate() dispatches via call_soon_threadsafe (thread-safe,
            # so it can't create the Task synchronously inline) — yield once
            # so that queued callback gets to run and set it.
            await asyncio.sleep(0)
        task, self._pending_teardown_task = self._pending_teardown_task, None
        if task is not None:
            try:
                await task
            except Exception:
                pass  # the task itself already logs its own failure

    def _dispatch_teardown_task(self, coro):
        """Fire `coro` off onto the event loop (thread-safe — safe to call
        from any thread, mirroring async_fire_and_forget) and remember the
        resulting Task so a later async_deactivate() can await it instead of
        silently dropping it when the caller (e.g. FxHost.shutdown) tears
        the thread executor down right after deactivate() returns."""
        self._teardown_dispatched = True

        def callback():
            self._pending_teardown_task = asyncio.create_task(coro)

        self._ledfx.loop.call_soon_threadsafe(callback)

    def set_offline(self):
        self.deactivate()
        self._online = False
        self._ledfx.events.fire_event(DevicesUpdatedEvent(self.id))

    @abstractmethod
    def flush(self, data):
        """
        Flushes the provided data to the device. This abstract method must be
        overwritten by the device implementation.
        """

    @property
    def name(self):
        return self._config["name"]

    @property
    def max_refresh_rate(self):
        return self._config["refresh_rate"]

    @property
    def refresh_rate(self):
        if self.priority_virtual:
            return self.priority_virtual.refresh_rate
        else:
            _LOGGER.warning(
                "refresh_rate() set 30 as %s has no priority_virtual", self.id
            )
            return 30

    @cached_property
    def priority_virtual(self):
        """
        Returns the first virtual that has the highest refresh rate of all virtuals
        associated with this device
        """
        if not any(virtual.active for virtual in self._virtuals_objs):
            return None

        refresh_rate = max(
            virtual.refresh_rate
            for virtual in self._virtuals_objs
            if virtual.active
        )
        return next(
            virtual
            for virtual in self._virtuals_objs
            if virtual.refresh_rate == refresh_rate
        )

    @cached_property
    def _virtuals_objs(self):
        return list(
            self._ledfx.virtuals.get(virtual_id)
            for virtual_id in self.virtuals
        )

    @property
    def active_virtuals(self):
        """
        list of id of the virtuals active on this device.
        it's a list bc there can be more than one virtual streaming
        to a device.
        """
        return list(
            virtual.id for virtual in self._virtuals_objs if virtual.active
        )

    @property
    def online(self):
        """
        bool indicator of online status
        """
        return self._online

    @cached_property
    def virtuals(self):
        return list(segment[0] for segment in self._segments)

    def add_segments_batch(self, virtual_id, segments, force=False):
        """Add multiple segments efficiently with single overlap check.

        Args:
            virtual_id: Virtual ID owning these segments
            segments: List of (start_pixel, end_pixel) tuples
            force: If True, deactivate overlapping virtuals
        """
        # Streaming mode only applies to device's own virtual vs external virtuals
        # Multiple external virtuals can coexist if they don't overlap (checked later)

        # If the device's own virtual is activating, deactivate all external virtuals
        # streaming to this device (exit streaming mode)
        if virtual_id == self.id:
            external_virtuals = set()
            for _virtual_id, _, _ in self._segments:
                if _virtual_id != self.id:
                    external_virtuals.add(_virtual_id)

            if external_virtuals:
                _LOGGER.info(
                    "Device %s: Device virtual '%s' activating - deactivating external virtuals: %s",
                    self.id,
                    self.id,
                    external_virtuals,
                )
                for _virtual_id in external_virtuals:
                    external_virtual = self._ledfx.virtuals.get(_virtual_id)
                    if external_virtual and external_virtual.active:
                        external_virtual.deactivate()

        # If a non-device virtual is adding segments to this device,
        # deactivate the device's own virtual to enter streaming mode
        # (but allow multiple external virtuals - overlap check below will handle conflicts)
        elif virtual_id != self.id:
            device_virtual = self._ledfx.virtuals.get(self.id)
            if device_virtual and device_virtual.active:
                _LOGGER.info(
                    "Device %s: Deactivating device virtual '%s' as external virtual '%s' is streaming",
                    self.id,
                    self.id,
                    virtual_id,
                )
                device_virtual.deactivate()

        # Efficient overlap detection using sorted intervals
        overlapping_virtuals = set()

        # Skip overlap checking for gap devices (they are placeholders, not real hardware)
        if is_gap_device(self):
            overlapping_virtuals = set()
        else:
            # Group existing segments by virtual_id and sort by start position
            existing_by_virtual = {}
            for _virtual_id, segment_start, segment_end in self._segments:
                if _virtual_id == virtual_id:
                    continue
                if _virtual_id not in existing_by_virtual:
                    existing_by_virtual[_virtual_id] = []
                existing_by_virtual[_virtual_id].append(
                    (segment_start, segment_end)
                )

            # Sort each virtual's segments for binary search
            for _virtual_id in existing_by_virtual:
                existing_by_virtual[_virtual_id].sort()

            # Check each new segment against sorted existing segments
            for start_pixel, end_pixel in segments:
                for (
                    _virtual_id,
                    sorted_segments,
                ) in existing_by_virtual.items():
                    # Binary search to find first segment that could overlap
                    # A segment at position i overlaps if: segment[i].end >= start_pixel AND segment[i].start <= end_pixel
                    left, right = 0, len(sorted_segments)
                    found_overlap = False

                    # Find first segment where segment_end >= start_pixel
                    while left < right:
                        mid = (left + right) // 2
                        if (
                            sorted_segments[mid][1] < start_pixel
                        ):  # segment_end < start_pixel
                            left = mid + 1
                        else:
                            right = mid

                    # Check segments starting from 'left' until we're past end_pixel
                    for i in range(left, len(sorted_segments)):
                        segment_start, segment_end = sorted_segments[i]
                        if segment_start > end_pixel:
                            # All remaining segments are beyond our range
                            break
                        # Check for actual overlap
                        overlap = (
                            min(segment_end, end_pixel)
                            - max(segment_start, start_pixel)
                            + 1
                        )
                        if overlap > 0:
                            overlapping_virtuals.add(_virtual_id)
                            found_overlap = True
                            break

                    if found_overlap and not force:
                        # Early exit if not forcing - we just need one overlap to fail
                        break

                if overlapping_virtuals and not force:
                    break

        if overlapping_virtuals:
            virtual = self._ledfx.virtuals.get(virtual_id)
            virtual_name = virtual.name if virtual else virtual_id
            if force:
                for _virtual_id in overlapping_virtuals:
                    blocking_virtual = self._ledfx.virtuals.get(_virtual_id)
                    if blocking_virtual:
                        blocking_virtual.deactivate()
            else:
                blocking_names = [
                    self._ledfx.virtuals.get(v).name
                    for v in overlapping_virtuals
                    if self._ledfx.virtuals.get(v) is not None
                ]
                msg = f"Failed to activate effect! '{virtual_name}' overlaps with active virtual(s): {', '.join(blocking_names)}"
                _LOGGER.warning(msg)
                raise ValueError(msg)

        # Add all segments
        needs_cache_invalidation = virtual_id not in (
            segment[0] for segment in self._segments
        )
        for start_pixel, end_pixel in segments:
            self._segments.append((virtual_id, start_pixel, end_pixel))

        if needs_cache_invalidation:
            self.invalidate_cached_props()

    def clear_virtual_segments(self, virtual_id):
        new_segments = []
        for segment in self._segments:
            if segment[0] != virtual_id:
                new_segments.append(segment)
            else:
                if self._pixels is not None:
                    if self._ledfx.config.get("flush_on_deactivate", False):
                        # SpotFX deviation (live-resize-fix, 2026-12-06): a
                        # stored segment can momentarily describe a bigger
                        # (or smaller) range than self._pixels actually is
                        # — mid a live pixel_count change, this runs before
                        # the device's own segment metadata has caught up
                        # to the new size. Clip to the buffer's real bounds
                        # and size the zero-fill from that clipped range,
                        # rather than the segment's own width, so this can
                        # never raise "could not broadcast input array...".
                        start = segment[1]
                        end = min(segment[2], self._pixels.shape[0] - 1)
                        if end >= start:
                            self._pixels[start : end + 1] = np.zeros(
                                (end - start + 1, 3)
                            )
        self._segments = new_segments

        if self.priority_virtual:
            if virtual_id == self.priority_virtual.id:
                self.invalidate_cached_props()

    def clear_segments(self):
        self._segments = []
        self.invalidate_cached_props()

    def invalidate_cached_props(self):
        # invalidate cached properties
        for prop in ["priority_virtual", "_virtuals_objs", "virtuals"]:
            if hasattr(self, prop):
                delattr(self, prop)

    def _cleanup_virtual_from_scenes(self, virtual_id):
        """Remove a virtual from all scene configurations."""
        ledfx_scenes = self._ledfx.config["scenes"].copy()
        for scene_id, scene_config in ledfx_scenes.items():
            self._ledfx.config["scenes"][scene_id]["virtuals"] = {
                _virtual_id: effect
                for _virtual_id, effect in scene_config["virtuals"].items()
                if _virtual_id != virtual_id
            }

    async def remove_from_virtuals(self):
        """Remove segments referencing this device from all virtuals.

        Any virtual (auto-generated or user-created) that loses all of
        its segments as a result is destroyed along with its scene
        references and config entries.  This prevents persisting
        "poisoned" zero-segment virtuals that would crash startup when
        their effect is restored.
        """

        # Collect ids of virtuals to destroy after the iteration
        virtuals_to_destroy = []
        for virtual in self._ledfx.virtuals.values():
            if not any(segment[0] == self.id for segment in virtual._segments):
                continue

            active = virtual.active
            if active:
                virtual.deactivate()
            virtual._segments = list(
                segment
                for segment in virtual._segments
                if segment[0] != self.id
            )
            # Invalidate cached properties that depend on _segments
            virtual.invalidate_cached_props()

            # If the virtual has no segments left, it cannot host an
            # effect.  Destroy it regardless of auto_generated status to
            # avoid persisting an invalid state that crashes on restart.
            if len(virtual._segments) == 0:
                virtual.clear_effect()
                self._cleanup_virtual_from_scenes(virtual.id)
                virtuals_to_destroy.append(virtual.id)
                _LOGGER.info(
                    "Virtual %s lost all segments after device %s removal; "
                    "scheduled for destruction",
                    virtual.id,
                    self.id,
                )
                continue

            if (
                hasattr(virtual, "virtual_cfg")
                and virtual.virtual_cfg is not None
            ):
                virtual.virtual_cfg["segments"] = virtual.segments

            if active:
                virtual.activate()

        for id in virtuals_to_destroy:
            virtual = self._ledfx.virtuals.get(id)
            if virtual is None:
                continue
            virtual.clear_effect()
            device_id = virtual.is_device
            device = self._ledfx.devices.get(device_id)
            # Skip destroying the device we are currently processing;
            # the caller is responsible for that.
            if device is not None and device_id != self.id:
                await device.remove_from_virtuals()
                self._ledfx.devices.destroy(device_id)

                # Update the configuration
                self._ledfx.config["devices"] = [
                    _device
                    for _device in self._ledfx.config["devices"]
                    if _device["id"] != device_id
                ]

            # cleanup this virtual from any scenes (may already be done,
            # but idempotent)
            self._cleanup_virtual_from_scenes(id)

            self._ledfx.virtuals.destroy(id)

            # Update the configuration
            self._ledfx.config["virtuals"] = [
                virtual
                for virtual in self._ledfx.config["virtuals"]
                if virtual["id"] != id
            ]

        # Save the configuration once after all deletions
        if virtuals_to_destroy:
            save_config(
                config=self._ledfx.config,
                config_dir=self._ledfx.config_dir,
            )

    async def add_postamble(self):
        # over ride in child classes for device specific behaviours
        pass

    def sub_v(self, name, icon, segs, rows):
        compound_name = f"{self.name}-{name}"
        _LOGGER.info("Creating a virtual for device %s", compound_name)
        virtual_id = generate_id(compound_name)
        icon_name = get_icon_name(compound_name)
        if icon_name == "wled" and icon is not None:
            icon_name = icon
        virtual_config = {
            "name": compound_name,
            "icon_name": icon_name,
            "transition_time": 0,
            "rows": rows,
        }

        segments = []
        for seg in segs:
            segments.append([self.id, seg[0], seg[1], False])

        # Create the virtual
        virtual = self._ledfx.virtuals.create(
            id=virtual_id,
            config=virtual_config,
            ledfx=self._ledfx,
            auto_generated=True,
        )

        # Create segment on the virtual
        virtual.update_segments(segments)

        # Update the configuration
        self._ledfx.config["virtuals"].append(
            {
                "id": virtual.id,
                "config": virtual.config,
                "segments": virtual.segments,
                "is_device": False,
                "auto_generated": True,
            }
        )

        virtual.virtual_cfg = self._ledfx.config["virtuals"][-1]


@BaseRegistry.no_registration
class MidiDevice(Device):
    pass


@BaseRegistry.no_registration
class NetworkedDevice(Device):
    """
    Networked device, handles resolving IP
    """

    CONFIG_SCHEMA = vol.Schema(
        {
            vol.Required(
                "ip_address",
                description="Hostname or IP address of the device",
            ): str,
        }
    )

    async def async_initialize(self):
        self._destination = None
        await self.resolve_address()

    async def resolve_address(self, success_callback=None):
        try:
            self._destination = await resolve_destination(
                self._ledfx.loop,
                self._ledfx.thread_executor,
                self._config["ip_address"],
            )
            _LOGGER.info(
                "Device %s: Resolved destination to %s",
                self.name,
                self._destination,
            )
            self._online = True
            if success_callback:
                success_callback()
        except ValueError as msg:
            self._online = False
            _LOGGER.warning("Device %s: %s", self.name, msg)

    def activate(self, *args, **kwargs):
        if self._destination is None:
            msg = f"Device {self.name}: Failed to activate, is it online?"
            _LOGGER.warning(msg)
            callback = partial(self.activate, *args, **kwargs)
            async_fire_and_forget(
                self.resolve_address(success_callback=callback),
                loop=self._ledfx.loop,
            )
        else:
            self._online = True
            super().activate(*args, **kwargs)

    @property
    def destination(self):
        if self._destination is None:
            _LOGGER.warning(
                "Device %s: Searching for device... Is it online?", self.name
            )
            async_fire_and_forget(
                self.resolve_address(), loop=self._ledfx.loop
            )
            return
        else:
            return self._destination


@BaseRegistry.no_registration
class UDPDevice(NetworkedDevice):
    CONFIG_SCHEMA = vol.Schema(
        {
            vol.Required(
                "port",
                description="Port for the UDP device",
            ): vol.All(int, vol.Range(min=1, max=65535)),
        }
    )

    def activate(self):
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        _LOGGER.debug(
            "%s sender for %s started.",
            self._device_type,
            self._config["name"],
        )
        super().activate()

    def deactivate(self):
        super().deactivate()
        _LOGGER.debug(
            "%s sender for %s stopped.",
            self._device_type,
            self._config["name"],
        )
        self._sock = None


class AvailableCOMPorts:
    ports = serial.tools.list_ports.comports()

    available_ports = [""]

    for p in ports:
        available_ports.append(p.device)


@BaseRegistry.no_registration
class SerialDevice(Device):
    CONFIG_SCHEMA = vol.Schema(
        {
            vol.Required(
                "com_port",
                description="COM port for Adalight compatible device",
                default="",
            ): vol.In(list(AvailableCOMPorts.available_ports)),
            vol.Required(
                "baudrate", description="baudrate", default=500000
            ): vol.All(int, vol.Range(min=115200)),
        }
    )

    def __init__(self, ledfx, config):
        super().__init__(ledfx, config)
        self.serial = None
        self.baudrate = self._config["baudrate"]
        self.com_port = self._config["com_port"]

    def activate(self):
        try:
            if self.serial and self.serial.isOpen:
                return

            self.serial = serial.Serial(self.com_port, self.baudrate)
            if self.serial.isOpen:
                super().activate()
                self._online = True

        except serial.SerialException:
            _LOGGER.warning(
                "Serial Error: Please ensure your device is connected, functioning and the correct COM port is selected."
            )
            self.set_offline()

    def deactivate(self):
        super().deactivate()
        if self.serial:
            self.serial.close()


class Devices(RegistryLoader):
    """Thin wrapper around the device registry that manages devices"""

    PACKAGE_NAME = "fx.devices"

    def __init__(self, ledfx):
        super().__init__(ledfx, Device, self.PACKAGE_NAME)

        def on_shutdown(e):
            self.deactivate_devices()

        self._ledfx.events.add_listener(on_shutdown, Event.LEDFX_SHUTDOWN)

    def create_from_config(self, config):
        for device in config:
            _LOGGER.info("Loading device from config: %s", device)
            try:
                self._ledfx.devices.create(
                    id=device["id"],
                    type=device["type"],
                    config=device["config"],
                    ledfx=self._ledfx,
                )
            except Exception as e:
                # be very prolific on ignoring devices if they are bad
                _LOGGER.warning(
                    "Failed to load device %s: %s",
                    device.get("id", "unknown"),
                    e,
                )

    def deactivate_devices(self):
        for device in self.values():
            device.deactivate()

    async def async_deactivate_devices(self):
        # One device that fails to stop must not leave the rest sending.
        for device in self.values():
            try:
                await device.async_deactivate()
            except Exception:
                _LOGGER.exception("%s: deactivate failed", device.id)

    def get_device(self, device_id):
        for device in self.values():
            if device_id == device.id:
                return device
        return None

    async def async_initialize_devices(self):
        tasks = [
            device.async_initialize()
            for device in self.values()
            if hasattr(device, "async_initialize")
        ]

        results = await asyncio.gather(*tasks, return_exceptions=True)

        for result in results:
            if type(result) is ValueError:
                _LOGGER.warning(result)

    async def add_new_device(self, device_type, device_config):
        """
        Creates a new device.
        """
        # First, we try to make sure this device doesn't share a destination with any existing device
        if "ip_address" in device_config.keys():
            device_config["ip_address"] = clean_ip(device_config["ip_address"])
            device_ip = device_config["ip_address"]
            try:
                resolved_dest = await resolve_destination(
                    self._ledfx.loop, self._ledfx.thread_executor, device_ip
                )
            except ValueError:
                _LOGGER.warning(
                    "Discarding device %s as it could not be resolved.",
                    device_ip,
                )
                return

            for existing_device in self._ledfx.devices.values():
                if "ip_address" in existing_device.config.keys() and (
                    existing_device.config["ip_address"] == device_ip
                    or existing_device.config["ip_address"] == resolved_dest
                    or resolved_dest
                    == getattr(existing_device, "_destination", None)
                ):
                    self.run_device_ip_tests(
                        device_type, device_config, existing_device
                    )

        # If WLED device, get all the necessary config from the device itself
        if device_type == "wled":
            wled = WLED(resolved_dest)
            wled_config = await wled.get_config()

            led_info = wled_config["leds"]
            # If we've found the device via WLED scan, it won't have a custom name from the frontend
            # However if it's "WLED" (i.e, Default) then we will name the device exactly how WLED does, by using the second half of it's MAC address
            # This allows us to respect the users choice of names if adding a WLED device via frontend
            # I turned black off as this logic is clearer on one line
            # fmt: off
            if "name" in device_config.keys() and device_config["name"] is not None:
                wled_name = device_config["name"]
            elif wled_config["name"] == "WLED":
                wled_name = f"{wled_config['name']}-{wled_config['mac'][6:]}".upper()
            else:
                wled_name = wled_config['name']
            # fmt: on
            wled_count = led_info["count"]
            wled_rgbmode = led_info["rgbw"]
            wled_build = wled_config["vid"]

            if wled_support_DDP(wled_build):
                _LOGGER.info("WLED build Supports DDP: %s", wled_build)
                sync_mode = "DDP"
            else:
                _LOGGER.info(
                    "WLED build pre DDP, default to UDP: %s", wled_build
                )
                sync_mode = "UDP"

            icon_name = get_icon_name(wled_name)

            wled_config = {
                "name": wled_name,
                "pixel_count": wled_count,
                "icon_name": icon_name,
                "rgbw_led": wled_rgbmode,
                "sync_mode": sync_mode,
            }

            device_config.update(wled_config)

        device_id = generate_id(device_config["name"])

        # Create the device
        _LOGGER.info(
            "Adding device of type %s with config %s",
            device_type,
            device_config,
        )
        device = self._ledfx.devices.create(
            id=device_id,
            type=device_type,
            config=device_config,
            ledfx=self._ledfx,
        )

        if hasattr(device, "async_initialize"):
            await device.async_initialize()

        device_config = device.config
        if device_type == "wled":
            device_config["name"] = wled_name
        # Update and save the configuration
        self._ledfx.config["devices"].append(
            {
                "id": device.id,
                "type": device.type,
                "config": device_config,
            }
        )

        # Generate virtual configuration for the device
        _LOGGER.info("Creating a virtual for device %s", device.name)
        virtual_id = generate_id(device.name)
        virtual_config = {
            "name": device.name,
            "icon_name": device_config["icon_name"],
            "rows": device_config.get("rows", 1),
        }

        if device_type == "wled":
            if "matrix" in led_info.keys():
                if "h" in led_info["matrix"].keys():
                    virtual_config["rows"] = led_info["matrix"]["h"]

        segments = [[device.id, 0, device_config["pixel_count"] - 1, False]]

        # Create the virtual
        virtual = self._ledfx.virtuals.create(
            id=virtual_id,
            config=virtual_config,
            ledfx=self._ledfx,
            is_device=device.id,
            auto_generated=False,
        )

        # Create the device as a single segment on the virtual
        virtual.update_segments(segments)

        # Update the configuration
        self._ledfx.config["virtuals"].append(
            {
                "id": virtual.id,
                "config": virtual.config,
                "segments": virtual.segments,
                "is_device": device.id,
                "auto_generated": virtual.auto_generated,
            }
        )

        virtual.virtual_cfg = self._ledfx.config["virtuals"][-1]

        self._ledfx.events.fire_event(DeviceCreatedEvent(device.name))
        await device.add_postamble()

        # Finally, save the config to file!
        save_config(
            config=self._ledfx.config,
            config_dir=self._ledfx.config_dir,
        )

        return device

    async def set_wleds_sync_mode(self, mode):
        for device in self.values():
            if (
                device.type == "wled"
                and device.pixel_count > 480
                and device.config["sync_mode"] != mode
            ):
                device.wled.set_sync_mode(mode)
                await device.wled.flush_sync_settings()
                device.update_config({"sync_mode": mode})

    def generate_device_ip_tests(self, new_type, new_config, pre_device):
        """
        Generate tests to check if the devices are compatible with each other on a common IP

        There are various scenarios where devices can coexist on the same IP address
        1) device types with different port numbers or other access methods
        2) common device types that have secondary checks that must be performed
           for example e131 / artnet universe or openrgb openrgb_id
           port number could also be considered here

        Explicit device approval tests should be added prior to the final is_general_port_separated test
        which is a catch-all for any device type that does not have a specific test

        Args:
            new_type (_type_): new_config does not carry device type so must be explicit
            new_config (_type_): config from creation of new device
            pre_device (_type_): config from pre-existing device

        Yields:
            bool: True if the devices can explicity coexist, False if there is no rejection
            ValueError: if the devices cannot coexist due to a hard failure
        """
        for test in [
            self.is_wled_duplicate,
            self.is_universe_separated,
            self.is_openrgb_id_separated,
            self.is_osc_port_path_separated,
            self.is_ddp_destination_separated,
            self.is_hue_group_separated,
            self.is_general_port_separated,
        ]:
            yield test(new_type, new_config, pre_device)

    def run_device_ip_tests(self, new_type, new_config, pre_device):
        """
        Run tests to check if the devices are compatible with each other on a common IP
        This function will reach the end and return if no tests hard succeeded or hard failed
        Individual tests with will
            return False for a soft fail = coexistance was not covered by the test for success or hard fail
            return True for success = coexistance is viable and device should be created
            raise ValueError with suitable message for hard fail = coexistance is not viable and device should not be created

        Args:
            new_type (_type_): new_config does not carry device type so must be explicit
            new_config (_type_): config from creation of new device
            pre_device (_type_): config from pre-existing device
        """

        for result in self.generate_device_ip_tests(
            new_type, new_config, pre_device
        ):
            if result:
                return

        # No test explicitly approved coexistence - reject by default
        msg = f"Ignoring {new_config.get('ip_address', 'unknown')}: Shares IP with existing device {pre_device.name} and no coexistence rule matched"
        _LOGGER.info(msg)
        raise ValueError(msg)

    def is_wled_duplicate(self, new_type, new_config, pre_device):
        """
        Check if the new WLED device is a duplicate of an existing WLED device
        on the same IP address.
        """
        if new_type == "wled" and pre_device.type == "wled":
            msg = f"Ignoring {new_config['ip_address']}: WLED device already exists as {pre_device.name}"
            _LOGGER.info(msg)
            raise ValueError(msg)
        return False

    def is_universe_separated(self, new_type, new_config, pre_device):
        """
        Check if the new device is universe separated from the pre-existing device
        """
        if new_type in ["e131", "artnet"] and pre_device.type in [
            "e131",
            "artnet",
        ]:
            if new_config["universe"] == pre_device.config["universe"]:
                msg = f'Ignoring {new_config["ip_address"]}: Shares IP and port {new_config["port"]} and starting universe with existing device {pre_device.name}'
                _LOGGER.info(msg)
                raise ValueError(msg)
            return True
        return False

    def is_openrgb_id_separated(self, new_type, new_config, pre_device):
        """
        Check if the new device is openrgb_id separated from the pre-existing device
        """
        if new_type == "openrgb" and pre_device.type == "openrgb":
            if new_config["openrgb_id"] == pre_device.config["openrgb_id"]:
                msg = f"Ignoring {new_config['ip_address']}: Shares IP and OpenRGB ID with existing device {pre_device.name}"
                _LOGGER.info(msg)
                raise ValueError(msg)
            return True
        return False

    def is_osc_port_path_separated(self, new_type, new_config, pre_device):
        """
        Check if the new device is osc port and path separated from the pre-existing device
        """
        if new_type == "osc" and pre_device.type == "osc":
            if new_config["port"] == pre_device.config["port"]:
                if new_config["path"] == pre_device.config["path"]:
                    if (
                        new_config["starting_addr"]
                        == pre_device.config["starting_addr"]
                    ):
                        msg = f"Ignoring {new_config['ip_address']}: Shares IP, Port, Path and starting address with existing device {pre_device.name}"
                        _LOGGER.info(msg)
                        raise ValueError(msg)
            return True
        return False

    def is_ddp_destination_separated(self, new_type, new_config, pre_device):
        """
        Check if the new device is DDP destination_id separated from the pre-existing device
        """
        if new_type == "ddp" and pre_device.type == "ddp":
            if new_config["port"] == pre_device.config["port"]:
                if new_config.get(
                    "destination_id", 1
                ) == pre_device.config.get("destination_id", 1):
                    msg = f"Ignoring {new_config['ip_address']}: Shares IP, port {new_config['port']} and destination_id with existing device {pre_device.name}"
                    _LOGGER.info(msg)
                    raise ValueError(msg)
            return True
        return False

    def is_hue_group_separated(self, new_type, new_config, pre_device):
        """
        Check if the new Hue device is group_name separated from the pre-existing Hue device
        """
        if new_type == "hue" and pre_device.type == "hue":
            if new_config["group_name"] == pre_device.config["group_name"]:
                msg = f"Ignoring {new_config['ip_address']}: Shares IP and group_name with existing device {pre_device.name}"
                _LOGGER.info(msg)
                raise ValueError(msg)
            return True
        return False

    def is_general_port_separated(self, new_type, new_config, pre_device):
        """
        Check if the new device is port separated from the pre-existing device
        """
        # e131 is a special case as its port number is not in the config, but in the library
        new_port = None
        pre_port = None
        if new_type == "e131":
            new_port = DEFAULT_PORT
        if pre_device.type == "e131":
            pre_port = DEFAULT_PORT
        if "port" in new_config:
            new_port = new_config["port"]
        if "port" in pre_device.config:
            pre_port = pre_device.config["port"]

        if new_port is not None and pre_port is not None:
            if new_port == pre_port:
                msg = f"Ignoring {new_config['ip_address']}: Shares IP and port with existing device {pre_device.name}"
                _LOGGER.info(msg)
                raise ValueError(msg)
            return True
        return False
