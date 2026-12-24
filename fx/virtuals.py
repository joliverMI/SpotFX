import logging
import sys
import threading
import time
from functools import cached_property
from typing import Optional

import numpy as np
import voluptuous as vol

from fx import device_rate, virtual_gain_mask
from fx.config import save_config
from fx.effects import DummyEffect
from fx.effects.math import CalibratorPatternCache, interpolate_pixels
from fx.effects.melbank import (
    MAX_FREQ,
    MIN_FREQ,
    FrequencyRange,
)
from fx.effects.oneshots.oneshot import Oneshot
from fx.events import (
    EffectClearedEvent,
    EffectSetEvent,
    Event,
    GlobalPauseEvent,
    VirtualConfigUpdateEvent,
    VirtualPauseEvent,
    VirtualUpdateEvent,
)
from fx.transitions import Transitions
from fx.utils import Teleplot, fps_to_sleep_interval, is_gap_device

_LOGGER = logging.getLogger(__name__)


class Virtual:
    CONFIG_SCHEMA = vol.Schema(
        {
            vol.Required(
                "name", description="Friendly name for the device"
            ): str,
            vol.Required(
                "mapping",
                description="Span: Effect spans all segments. Copy: Effect copied on each segment",
                default="span",
            ): vol.In(["span", "copy"]),
            vol.Optional(
                "complex_segments",
                description="Use complex segment mapping mode for performance",
                default=False,
            ): bool,
            vol.Required(
                "grouping",
                description="Number of physical pixels to combine into larger virtual pixel groups",
                default=1,
            ): vol.All(int, vol.Range(min=0)),
            vol.Optional(
                "icon_name",
                description="Icon for the device*",
                default="mdi:led-strip-variant",
            ): str,
            vol.Optional(
                "max_brightness",
                description="Max brightness for the device",
                default=1.0,
            ): vol.All(vol.Coerce(float), vol.Range(min=0, max=1)),
            vol.Optional(
                "center_offset",
                description="Number of pixels from the perceived center of the device",
                default=0,
            ): int,
            vol.Optional(
                "preview_only",
                description="Preview the pixels without updating the devices",
                default=False,
            ): bool,
            vol.Optional(
                "transition_time",
                description="Length of transition between effects",
                default=0.4,
            ): vol.All(
                vol.Coerce(float),
                vol.Range(min=0, max=5, min_included=True, max_included=True),
            ),
            vol.Optional(
                "transition_mode",
                description="Type of transition between effects",
                default="Add",
            ): vol.In([mode for mode in Transitions]),
            vol.Optional(
                "frequency_min",
                description="Lowest frequency for this virtual's audio reactive effects",
                default=MIN_FREQ,  # GET THIS FROM CORE AUDIO
            ): vol.All(
                vol.Coerce(int),
                vol.Range(
                    min=MIN_FREQ,
                    max=MAX_FREQ,
                ),
            ),  # AND HERE TOO,
            vol.Optional(
                "frequency_max",
                description="Highest frequency for this virtual's audio reactive effects",
                default=MAX_FREQ,  # GET THIS FROM CORE AUDIO
            ): vol.All(
                vol.Coerce(int),
                vol.Range(
                    min=MIN_FREQ,
                    max=MAX_FREQ,
                ),
            ),  # AND HERE TOO,
            vol.Optional(
                "rows",
                description="Amount of rows. > 1 if this virtual is a matrix",
                default=1,
            ): int,
            # we will hide this slider in the front end if rows is <= 1
            vol.Optional(
                "rotate",
                description="90 Degree rotations",
                default=0,
            ): vol.All(vol.Coerce(int), vol.Range(min=0, max=3)),
            # SpotFX dark mode: while True, Effect._apply_config hard-clamps
            # background_color to #000000 / background_brightness to 0 on this
            # virtual, so NO write path (PUT, tween, scene, preset) can light a
            # background. Set via POST /api/virtuals partial config merge.
            vol.Optional(
                "dark_lock",
                description="Force effect backgrounds to black while set",
                default=False,
            ): bool,
            # Shape map (SpotFX): text geometry of a shaped matrix (see
            # ledfx/shapemap.py). Compiles into the gap/LED segment list plus
            # per-LED resample gather tables consumed by flush().
            vol.Optional(
                "shape_map",
                description="Shape-map text for shaped matrices ('' = none)",
                default="",
            ): str,
            vol.Optional(
                "shape_resample",
                description="Kernel-resample rendered frames onto the shape's LEDs",
                default=True,
            ): bool,
            vol.Optional(
                "shape_resample_blend",
                description="Resample kernel blend: 0 = area average, 1 = catchment max",
                default=0.35,
            ): vol.All(vol.Coerce(float), vol.Range(min=0.0, max=1.0)),
        }
    )

    # vol.Required(
    #     "start_pixel",
    #     description="First pixel the virtual will map onto device (inclusive)",
    # ): int,
    # vol.Required(
    #     "end_pixel",
    #     description="Last pixel the virtual will map onto device (inclusive)",
    # ): int,
    # vol.Optional(
    #     "invert",
    #     description="Reverse the virtual mapping onto this device",
    #     default=False,
    # ): bool,

    _paused = False
    _active = False
    _output_thread = None
    _active_effect = None
    _transition_effect = None

    if (
        sys.version_info[0] == 3 and sys.version_info[1] >= 11
    ) or sys.version_info[0] >= 4:
        _min_time = time.get_clock_info("perf_counter").resolution
    else:
        _min_time = time.get_clock_info("monotonic").resolution

    def _validate_and_set_frequency_range(self, config):
        """Ensure frequency_min < frequency_max, adjusting values if needed, then set frequency_range."""
        # Handle equality first
        if config["frequency_min"] == config["frequency_max"]:
            if config["frequency_max"] < MAX_FREQ:
                config["frequency_max"] += 1
            else:
                config["frequency_min"] -= 1
            _LOGGER.warning(
                "Frequency range was zero-width. Adjusted to %s-%s Hz.",
                config["frequency_min"],
                config["frequency_max"],
            )
        # Then handle inversion
        elif config["frequency_min"] > config["frequency_max"]:
            _LOGGER.warning(
                "frequency_min (%s) must be less than frequency_max (%s). Swapping values.",
                config["frequency_min"],
                config["frequency_max"],
            )
            config["frequency_min"], config["frequency_max"] = (
                config["frequency_max"],
                config["frequency_min"],
            )

        # Update frequency range object
        self.frequency_range = FrequencyRange(
            config["frequency_min"], config["frequency_max"]
        )

    def __init__(self, ledfx, config):
        self._ledfx = ledfx
        self._config = config
        # the multiplier to fade in/out of an effect. -ve values mean fading
        # in, +ve mean fading out
        self.fade_timer = 0
        self._segments = []
        self._calibration = False
        self._hl_state = False
        self._hl_device = None
        self._hl_start = 0
        self._hl_end = 0
        self._hl_step = 1
        self._oneshots = []
        self._os_active = False
        self.lock = threading.Lock()
        self.clear_handle = None
        self.fallback_effect_type = None
        self.fallback_active = False
        self.fallback_fire = False
        self.fallback_config = None
        self.fallback_timer = None
        self.fallback_suppress_transition = False
        self._streaming = False
        self.complex_segments = self._config.get("complex_segments", False)

        # Precompiled device remap structure for fast pixel mapping
        # Maps virtual indices to device indices per device
        self._device_remap: dict = {}

        # Shape map (see ledfx/shapemap.py): compiled shape + resample gather
        # tables. Both are swapped by single reference assignment so flush()
        # can take a local ref without extra locking. None = unmapped virtual,
        # flush behaves exactly as before.
        self._shape = None
        self._resample = None
        self._compile_shape()

        self._debug_flush_total = 0.0
        self._debug_last_report = time.perf_counter()
        self._debug_flush_frames = 0

        # Initialize calibration cache per instance to avoid concurrent access issues
        self._calibration_cache = CalibratorPatternCache()

        # Validate, adjust, and initialize frequency range
        self._validate_and_set_frequency_range(self._config)

        # Initialize transitions - will be resized in _reactivate_effect() when effect activates
        self.transitions = Transitions(0)

        # list of devices in order of their mapping on the virtual
        # [[id, start, end, invert]...]
        # not a very good schema, but vol seems a bit handicapped in terms of lists.
        # this won't necessarily ensure perfectly validated segments, but it at
        # least gives an idea of the format
        self.SEGMENTS_SCHEMA = vol.Schema([self.validate_segment])

    def __del__(self):
        self.active = False

    def _valid_id(self, id):
        device = self._ledfx.devices.get(id)
        if device is not None:
            return id
        else:
            msg = f"Invalid device id: {id}"
            _LOGGER.warning(msg)
            raise ValueError(msg)

    def activate_segments(self, segments):
        # Always use optimized batch mode for segment activation
        # Group segments by device for batch adding
        segments_by_device = {}
        for segment in segments:
            device_id, start_pixel, end_pixel = segment[0], segment[1], segment[2]
            # Skip gap devices - they are configuration placeholders, never
            # registered in the device registry (so device will be None)
            if device_id.startswith("gap-"):
                continue
            device = self._ledfx.devices.get(device_id)
            if device is None or is_gap_device(device):
                continue
            if device_id not in segments_by_device:
                segments_by_device[device_id] = []
            segments_by_device[device_id].append((start_pixel, end_pixel))

        # Activate devices and add all segments in batch
        for device_id, device_segments in segments_by_device.items():
            device = self._ledfx.devices.get(device_id)
            if not device.is_active():
                device.activate()
            device.add_segments_batch(self.id, device_segments, force=True)

    def deactivate_segments(self):
        for device in self._devices:
            device.clear_virtual_segments(self.id)

    def validate_segment(self, segment):
        valid = True
        msg = None

        if len(segment) not in (4, 5):
            msg = f"Invalid segment format: {segment}, should be [device_id, start, end, invert] or [device_id, start, end, invert, offset]"
            valid = False

        if len(segment) == 5:
            device_id, start_pixel, end_pixel, invert, offset = segment
        else:
            device_id, start_pixel, end_pixel, invert = segment
            offset = 0
            # Preserve previously-set offset when the UI (which doesn't know
            # about offsets) submits a 4-tuple for a segment that already has
            # a non-zero offset stored. Match on (device_id, start, end).
            for existing in getattr(self, "_segments", None) or []:
                if (
                    len(existing) >= 5
                    and existing[0] == device_id
                    and existing[1] == start_pixel
                    and existing[2] == end_pixel
                ):
                    offset = existing[4]
                    break

        # Get device for validation
        device = self._ledfx.devices.get(device_id)

        # gap- IDs are configuration placeholders that are never registered
        # as real devices, so skip validation entirely
        if device_id.startswith("gap-"):
            return segment

        if device is None:
            msg = f"Invalid device id: {device_id}"
            valid = False
        # Skip validation for gap devices - they are dummy placeholders
        elif is_gap_device(device):
            return [device_id, start_pixel, end_pixel, invert, int(offset)]
        elif (
            start_pixel < 0
            or end_pixel < 0
            or start_pixel > end_pixel
            or start_pixel >= device.pixel_count
            or end_pixel >= device.pixel_count
        ):
            _LOGGER.warning(
                "Invalid segment pixels in Virtual '%s': segment('%s' (%s, %s)) valid pixels between (0, %s)",
                self.name,
                device.name,
                start_pixel,
                end_pixel,
                device.pixel_count - 1,
            )
            if start_pixel < 0:
                start_pixel = 0
            if end_pixel < 0:
                end_pixel = 0
            if start_pixel > end_pixel:
                start_pixel = end_pixel
            if start_pixel >= device.pixel_count:
                start_pixel = device.pixel_count - 1
            if end_pixel >= device.pixel_count:
                end_pixel = device.pixel_count - 1
            segment = [device_id, start_pixel, end_pixel, invert, int(offset)]
            _LOGGER.warning("Fixed to %s", segment)

        if not valid:
            _LOGGER.error(msg)
            raise ValueError(msg)
        else:
            return [device_id, start_pixel, end_pixel, invert, int(offset)]

    def invalidate_cached_props(self):
        # invalidate cached properties
        for prop in [
            "pixel_count",
            "refresh_rate",
            "_devices",
            "_segments_by_device",
            "effective_pixel_count",
            "group_size",
        ]:
            if hasattr(self, prop):
                delattr(self, prop)

    def _reactivate_effect(self):
        self.clear_transition_effect()
        self.transitions = Transitions(self.effective_pixel_count)
        if self._active_effect is not None:
            self._active_effect._deactivate()
            if self.pixel_count > 0:
                self._active_effect.activate(self)

    def update_segments(self, segments_config):
        """
        Update the segments of the virtual with the given configuration.

        Args:
            segments_config (list): A list of segment configurations.

        Raises:
            ValueError: If the new set of segments cannot be activated.

        Returns:
            None
        """
        with self.lock:
            segments_config = [list(item) for item in segments_config]
            _segments = self.SEGMENTS_SCHEMA(segments_config)

            _pixel_count = self.pixel_count

            if _segments != self._segments:
                if self._active:
                    self.deactivate_segments()
                    # try to register this new set of segments
                    # if it fails, restore previous segments and raise the error
                    try:
                        self.activate_segments(_segments)
                    except ValueError:
                        self.deactivate_segments()
                        self.activate_segments(self._segments)
                        raise

                self._segments = _segments

                self.invalidate_cached_props()

                # Compile device remap structure for fast pixel mapping
                self._compile_device_remap()

                # Segments changed → rebuild (or guard-disable) the shape
                # resample tables against the new layout
                self._compile_resample_tables()

                # Restart active effect if total pixel count has changed
                # eg. devices might be reordered, but total pixel count is same
                # so no need to restart the effect
                if self.pixel_count != _pixel_count:
                    # chenging segments is a deep edit, just flush any transition
                    self._reactivate_effect()

                mode = self._config["transition_mode"]
                self.frame_transitions = self.transitions[mode]
            # Update internal config with new segment if it exists, device creation only substantiates this later, so we need the test
            if hasattr(self, "virtual_cfg") and self.virtual_cfg is not None:
                self.virtual_cfg["segments"] = self._segments

            _LOGGER.debug(
                "Virtual %s: updated with %s segments, totalling %s pixels",
                self.id,
                len(self._segments),
                self.pixel_count,
            )
            self._ledfx.virtuals.check_and_deactivate_devices()

    def _compile_device_remap(self):
        """
        Precompile device remap structure for fast pixel mapping in flush().
        Only active when complex_segments is enabled.
        Builds src (virtual indices) and dst (device indices) arrays per device.
        """
        device_remap = {}

        if not self.complex_segments:
            # Complex segments disabled - skip compilation
            self._device_remap = {}
            return

        if self._config["mapping"] != "span":
            # Only compile for span mode - copy mode needs different handling
            self._device_remap = {}
            return

        _LOGGER.info(
            "Virtual %s: compiling device remap for complex segments", self.id
        )

        # Group segments by device and build index arrays
        device_buffers = {}  # {device_id: {"src": list, "dst": list}}
        virtual_offset = 0

        for segment in self._segments:
            device_id = segment[0]
            device_start = segment[1]
            device_end = segment[2]
            reverse = segment[3]
            offset = segment[4] if len(segment) > 4 else 0
            segment_width = device_end - device_start + 1

            # Skip gap devices - they are placeholders for empty space
            # But still advance virtual_offset to consume those pixels from the virtual's buffer
            device = self._ledfx.devices.get(device_id)
            if is_gap_device(device):
                virtual_offset += segment_width
                continue

            # Skip segments with invalid width
            if segment_width <= 0:
                continue

            # Build virtual indices for this segment
            virtual_indices = np.arange(
                virtual_offset, virtual_offset + segment_width, dtype=np.int32
            )

            # Build device indices for this segment
            device_indices = np.arange(
                device_start, device_end + 1, dtype=np.int32
            )

            # Handle reverse flag by reversing virtual indices
            if reverse:
                virtual_indices = virtual_indices[::-1]

            # Apply per-segment rotational offset (positive shifts effect forward N LEDs)
            if offset:
                virtual_indices = np.roll(virtual_indices, offset)

            # Initialize device buffer if needed
            if device_id not in device_buffers:
                device_buffers[device_id] = {"src": [], "dst": []}

            # Append indices to device buffers
            device_buffers[device_id]["src"].append(virtual_indices)
            device_buffers[device_id]["dst"].append(device_indices)

            virtual_offset += segment_width

        # Convert lists to numpy arrays
        for device_id, buffers in device_buffers.items():
            device_remap[device_id] = {
                "src": (
                    np.concatenate(buffers["src"])
                    if buffers["src"]
                    else np.array([], dtype=np.int32)
                ),
                "dst": (
                    np.concatenate(buffers["dst"])
                    if buffers["dst"]
                    else np.array([], dtype=np.int32)
                ),
            }

        # Filter out devices that don't exist (like gap-mapping)
        device_remap = {
            device_id: remap
            for device_id, remap in device_remap.items()
            if self._ledfx.devices.get(device_id) is not None
        }

        self._device_remap = device_remap

    def set_preset(self, preset_info):
        """
        Sets the preset for the virtual.

        Args:
            preset_info (tuple): A tuple containing the category, effect_id, and preset_id of the preset.

        Returns:
            None
        """
        category, effect_id, preset_id = preset_info

        # Create the effect and add it to the virtual
        try:
            effect_config = self._ledfx.config[category][effect_id][preset_id][
                "config"
            ]
        except KeyError:
            _LOGGER.error("Cannot find preset: %s", preset_info)
            return
        effect = self._ledfx.effects.create(
            ledfx=self._ledfx, type=effect_id, config=effect_config
        )
        self.set_effect(effect)

    def set_fallback(self):
        """
        Sets the active effect to the stored fallback effect if available.
        """

        if self.fallback_active:
            if self.fallback_effect_type is not None:

                effect = self._ledfx.effects.create(
                    ledfx=self._ledfx,
                    type=self.fallback_effect_type,
                    config=self.fallback_config,
                )
                self.set_effect(effect, fallback=None)
                self.update_effect_config(effect)
                _LOGGER.info("%s set_fallback: suppress = False", self.name)
            else:
                # there was no active effect when the fallback effect started
                self.clear_effect()
                # and make sure we save the config with the effect removed
                self.virtual_cfg.pop("effect", None)

            save_config(
                config=self._ledfx.config,
                config_dir=self._ledfx.config_dir,
            )
            self.fallback_clear()

    def fallback_clear(self):
        """clear down all fallback behaviours, normally called after a fallback has completed"""
        self.fallback_effect_type = None
        if self.fallback_timer is not None:
            self.fallback_timer.cancel()
            self.fallback_timer = None
        self.fallback_suppress_transition = False
        self.fallback_active = False
        _LOGGER.info("%s fallback_clear: suppress = False", self.name)

    def fallback_start(self, fallback: float):
        """Suppress transitions, clear and start the fallback timer
        This funciton should only be called from within the virtual lock

        Args:
            fallback (float): Time in seconds to wait before firing the fallback
        """
        self.fallback_suppress_transition = True
        _LOGGER.info("%s fallback_start: suppress = True", self.name)

        if self.fallback_timer is not None:
            self.fallback_timer.cancel()
        _LOGGER.info("Setting fallback timer for %s seconds", fallback)
        self.fallback_timer = threading.Timer(fallback, self.fallback_fire_set)
        self.fallback_timer.start()
        self.fallback_active = True

    def fallback_fire_set_with_lock(self):
        """Use this function to trigger a fallback from an external source such as api calls"""
        with self.lock:
            self.fallback_fire_set()

    def fallback_fire_set(self):
        """clear fallback timers and trigger the fallback to enact"""
        if self.fallback_timer is not None:
            self.fallback_timer.cancel()
            self.fallback_timer = None
        if self.fallback_active:
            _LOGGER.info("%s fallback_fire_set", self.name)
            self.fallback_fire = True

    def set_effect(
        self,
        effect,
        fallback: Optional[float] = None,
        activate: bool = True,
        cut: bool = False,
        program=None,
    ):
        """
        Sets the active effect for the virtual device.

        Args:
            effect: The effect to set as the active effect.
            fallback: If not None, the current active effect is set as the fallback effect
                      and a fallback timer triggered for fallback seconds
                      If None, the new effect is set and any existing fallback timer is cleared
            activate: If True (the default, every interactive caller), the
                      virtual is activated once the effect is attached. If
                      False, the effect is attached and the virtual is left
                      exactly as inactive as it was.

                      SpotFX deviation, and it is load-bearing at CONFIG
                      LOAD. Activating a virtual is not a private act: it
                      registers segments on each backing device, and
                      `Device.add_segments_batch` deactivates every EXTERNAL
                      virtual streaming to a device whose OWN device-virtual
                      is activating. Restoring a stored effect onto a
                      virtual whose stored `active` is false used to
                      activate it anyway and then immediately deactivate it
                      again — a state round-trip with no net effect on
                      ITSELF but a permanent one on its neighbours: any
                      earlier-loaded external virtual sharing that device
                      was evicted and nothing ever brought it back. See
                      fx/VENDOR.md deviation #29 and
                      tests/test_cold_load_effect_restore.py.
            cut: If True, THIS call skips the virtual's stored crossfade
                      (`transition_mode`/`transition_time`) and switches
                      instantly — the outgoing effect is deactivated now
                      (so its deactivate() leaves its particle snapshot
                      for the incoming effect, particle_handoff's
                      no-transition path). The stored transition is NOT
                      touched: every later call blends exactly as before.
                      SpotFX deviation #63 (the drop-led scene switch's
                      hard cut, spectra/services/drop_switch.py).
            program: A TRANSITION PROGRAM (fx/effects/transition_program.
                      py) to run instead of the stored crossfade for THIS
                      call: it reads the outgoing effect's particles before
                      the outgoing deactivates, the switch then lands as a
                      cut, and the program composes onto the incoming
                      effect's own render until it hands its cloud over.
                      None (every caller but the facade's program path) is
                      byte-identical to before; a program that cannot read
                      the outgoing effect falls back to the ordinary path.
                      A switch arriving while a program runs finishes it
                      first (the cloud is handed over, never dropped).
                      SpotFX deviation #68.

        Raises:
            ValueError: If no configured device segments are available.
            RuntimeError: If an error occurs while setting the active effect.

        """
        with self.lock:
            if not self._devices:
                error = f"Virtual {self.id}: Cannot activate, no configured device segments"
                _LOGGER.warning(error)
                raise ValueError(error)

            if fallback is not None:
                _LOGGER.info("Fallback requested")
                if self._active_effect is None:
                    _LOGGER.info("No current _active_effect to fallback to")
                    self.fallback_effect_type = None
                elif not self.fallback_active:
                    self.fallback_effect_type = self._active_effect.type
                    self.fallback_config = self._active_effect.config
                    _LOGGER.info(
                        "Setting fallback to %s", self.fallback_effect_type
                    )
                # else: don't let new fallbacks override active fallbacks, just bump the timer
                self.fallback_start(fallback)

            # SpotFX deviation #68: a program still running hands its cloud
            # over before anything else changes; a new one reads the
            # outgoing effect's particles before that effect deactivates.
            running = getattr(self, "_program", None)
            if running is not None:
                self._program = None
                running.finish()
            if program is not None and not program.capture(
                self, self._active_effect
            ):
                program = None

            if (
                self._config["transition_mode"] != "None"
                and self._config["transition_time"] > 0
                and not self.fallback_suppress_transition
                and not cut
                and program is None
            ):
                self.transition_frame_total = (
                    self.refresh_rate * self._config["transition_time"]
                )
                self.transition_frame_counter = 0
                self.clear_transition_effect()

                if self._active_effect is None:
                    self._transition_effect = DummyEffect(
                        self.effective_pixel_count
                    )
                else:
                    self._transition_effect = self._active_effect
            else:
                # no transition effect to clean up, so clear the active effect now!
                self.clear_active_effect()
                self.clear_transition_effect()

            if fallback is None:
                # any effect being set without fallback will clear the fallback
                # remove suppression of transitions
                self.fallback_clear()

            self.flush_pending_clear_frame()

            self._active_effect = effect
            if self._active_effect is None:
                _LOGGER.warning(
                    "No effect was set (effect is None). Skipping activation for virtual '%s'.",
                    self.id,
                )
                return
            self._active_effect.activate(self)
            if program is not None:
                program.begin(self, self._active_effect)
                self._program = program
            self._ledfx.events.fire_event(
                EffectSetEvent(
                    self._active_effect.name,
                    self._active_effect.id,
                    self.id,
                    self._active_effect.type,
                    self._active,
                    self._streaming,
                )
            )
        if not activate:
            return
        try:
            self.active = True
        except RuntimeError:
            self.active = False
            raise

    def transition_to_active(self):
        self._active_effect = self._transition_effect
        self._transition_effect = None

    def active_to_transition(self):
        self._transition_effect = self._active_effect
        self._active_effect = None

    def clear_effect(self):
        with self.lock:
            # SpotFX deviation #68: never leave a program composing onto an
            # effect that is being cleared.
            running = getattr(self, "_program", None)
            if running is not None:
                self._program = None
                running.finish()
            self._ledfx.events.fire_event(EffectClearedEvent(self.id))
            self.clear_transition_effect()

            if (
                self._config["transition_mode"] != "None"
                and self._config["transition_time"] > 0
                and not self.fallback_suppress_transition
            ):
                self._transition_effect = self._active_effect
                self._active_effect = DummyEffect(self.effective_pixel_count)

                self.transition_frame_total = (
                    self.refresh_rate * self._config["transition_time"]
                )
                self.transition_frame_counter = 0
            else:
                # no transition effect to clean up, so clear the active effect now!
                self.clear_active_effect()

            self.flush_pending_clear_frame()

            delay = (
                0
                if self.fallback_suppress_transition
                else self._config["transition_time"]
            )
            self.clear_handle = self._ledfx.loop.call_later(
                delay, self.clear_frame
            )

    def flush_pending_clear_frame(self):
        if self.clear_handle is not None:
            self.clear_handle.cancel()
            self.clear_handle = None

    def clear_transition_effect(self):
        if self._transition_effect is not None:
            # Save effect_id before deactivating (in case deactivate clears it)
            effect_id = getattr(self._transition_effect, "id", None)
            self._transition_effect._deactivate()
            # CRITICAL: Remove effect from registry to allow garbage collection
            # Only destroy if it has an ID (DummyEffect doesn't have one)
            if effect_id is not None:
                self._ledfx.effects.destroy(effect_id)
        self._transition_effect = None

    def clear_active_effect(self):
        if self._active_effect is not None:
            # Save effect_id before deactivating (in case deactivate clears it)
            effect_id = getattr(self._active_effect, "id", None)
            self._active_effect._deactivate()
            # CRITICAL: Remove effect from registry to allow garbage collection
            # Only destroy if it has an ID (DummyEffect doesn't have one)
            if effect_id is not None:
                self._ledfx.effects.destroy(effect_id)
        self._active_effect = None

    def clear_frame(self):
        """
        Clears the frame by performing the following steps:
        1. Clears the active effect.
        2. Clears the transition effect.
        3. If the virtual device is active:
           - Clears all the pixel data by setting it to zeros.
           - Flushes the assembled frame to the device.
           - Fires a VirtualUpdateEvent to notify listeners of the updated frame.
           - Releases the lock.
           - Deactivates the virtual device.
        """
        # Little tricky logic here - we need to clear the active effect and
        # transition effect before we flush the frame, but we need to flush
        # the frame before we deactivate the virtual device. We also need to
        # make sure that we don't clear the frame if the virtual device is
        # not active.
        # All of this requires thread lock management that's a bit unwieldy

        assembled_frame = None
        with self.lock:
            self.clear_active_effect()
            self.clear_transition_effect()
            if self._active:
                assembled_frame = np.zeros((self.pixel_count, 3))
                self.flush(assembled_frame)
                self._fire_update_event(assembled_frame)

        # Deactivate the device - this requires the thread lock
        # Hence why we do it outside of the lock and after the frame is cleared
        # This is because the deactivate method will join the thread
        # and we don't want to call join while holding the lock
        if assembled_frame is not None:
            self.deactivate()

    def force_frame(self, color):
        """
        Force all pixels in device to color
        Use for pre-clearing in calibration scenarios
        """
        self.assembled_frame = np.full((self.effective_pixel_count, 3), color)
        self.flush(self.assembled_frame)
        self._fire_update_event()

    def _fire_update_event(self, frame=None):
        if frame is None:
            frame = self.assembled_frame

        self._ledfx.events.fire_event(
            VirtualUpdateEvent(
                self.id, self._effective_to_physical_pixels(frame)
            )
        )

    def set_calibration(self, calibration):
        self._calibration = calibration

    def set_highlight(self, state, device_id, start, end, flip):
        if self._calibration is False:
            return f"Cannot set highlight when {self.name} is not in calibration mode"

        self._hl_state = state
        if not state:
            return None

        device_id = device_id.lower()
        device = self._ledfx.devices.get(device_id)
        if device is None:
            return f"Device {device_id} not found"

        if start > device.pixel_count - 1 or end > device.pixel_count - 1:
            return f"start and end must be less than {device.pixel_count}"

        self._hl_device = device_id
        self._hl_start = start
        self._hl_end = end
        if flip:
            self._hl_step = -1
        else:
            self._hl_step = 1
        return None

    @property
    def active_effect(self):
        return self._active_effect

    def thread_function(self):
        while True:
            if not self._active:
                break
            start_time = time.perf_counter()

            if self.fallback_fire:
                self.set_fallback()
                self.fallback_fire = False

            # we need to lock before we test, or we could deactivate
            # between test and execution
            with self.lock:
                if (
                    self._active_effect
                    and self._active_effect.is_active
                    and hasattr(self._active_effect, "pixels")
                ):
                    # self.assembled_frame = await self._ledfx.loop.run_in_executor(
                    #     self._ledfx.thread_executor, self.assemble_frame
                    # )
                    self.assembled_frame = self.assemble_frame()
                    if self.assembled_frame is not None and not self._paused:
                        if not self._config["preview_only"]:
                            # self._ledfx.thread_executor.submit(self.flush)
                            # await self._ledfx.loop.run_in_executor(
                            #     self._ledfx.thread_executor, self.flush
                            # )
                            self.flush()

                        self._fire_update_event()

            # adjust for the frame assemble time, min allowed sleep 1 ms
            # this will be more frame accurate on high res sleep systems
            run_time = time.perf_counter() - start_time
            rate = self.refresh_rate
            interval = None
            if device_rate.active():
                # SpotFX deviations #43/#47: a runtime per-device cap (house
                # lighting's calm modes) and parking of a virtual that
                # lights nothing — only ever lowers the rate. A rate at or
                # below the vendored sleep table's 10 fps floor sleeps
                # 1/rate (device_rate.sleep_interval).
                lowered = device_rate.rate_for(rate, self._devices)
                if lowered != rate:
                    rate = lowered
                    interval = device_rate.sleep_interval(rate)
            sleep_time = max(
                0.001,
                (interval if interval is not None
                 else fps_to_sleep_interval(rate)) - run_time
            )
            time.sleep(sleep_time)

            # use an aggressive check for did we sleep against expected min clk
            # for all high res scenarios this will be passive
            # for unexpected high res sleep on windows scenarios it will adapt
            pass_time = time.perf_counter() - start_time
            if pass_time < (self._min_time / 2):
                time.sleep(max(0.001, self._min_time - pass_time))

    def assemble_frame(self):
        """
        Assembles the frame to be flushed.
        """
        # Get and process active effect frame
        self._active_effect._render()
        frame = self._active_effect.get_pixels()
        if frame is not None:
            frame[frame > 255] = 255
            frame[frame < 0] = 0
            # np.clip(frame, 0, 255, frame)

            if self._config["center_offset"]:
                frame = np.roll(frame, self._config["center_offset"], axis=0)

            # This part handles blending two effects together
            if (
                self._transition_effect is not None
                and self._transition_effect.is_active
                and hasattr(self._transition_effect, "pixels")
            ):
                # Get and process transition effect frame
                self._transition_effect._render()
                transition_frame = self._transition_effect.get_pixels()
                transition_frame[transition_frame > 255] = 255
                transition_frame[transition_frame < 0] = 0

                if self._config["center_offset"]:
                    transition_frame = np.roll(
                        transition_frame,
                        self._config["center_offset"],
                        axis=0,
                    )

                # Blend both frames together
                self.transition_frame_counter += 1
                self.transition_frame_counter = min(
                    max(self.transition_frame_counter, 0),
                    self.transition_frame_total,
                )

                if self.transition_frame_total == 0:
                    # the transition should happen immediately
                    weight = 1
                else:
                    # calculates how far in we are in the transition
                    # 0 = previous effect and 1 = next effect
                    weight = (
                        self.transition_frame_counter
                        / self.transition_frame_total
                    )

                # we will pre validate the transition, which will generate a sentry report if it fails and return False
                if self.transitions.pre_validate(frame, transition_frame):
                    # only call the transition effect if it will not crash
                    self.frame_transitions(
                        self.transitions, frame, transition_frame, weight
                    )
                if (
                    self.transition_frame_counter
                    == self.transition_frame_total
                ):
                    self.clear_transition_effect()

            np.multiply(frame, self._config["max_brightness"], frame)
            np.multiply(frame, self._ledfx.config["global_brightness"], frame)
            # SpotFX deviation #25: THE PER-VIRTUAL GAIN MASK — the one
            # application point (fx/virtual_gain_mask.py holds the map and
            # the reasoning). One multiply per frame, in the same place and
            # the same in-place form as the two brightness multiplies above,
            # so a per-pixel gain reaches the device driver AND the preview
            # tap for free. With no masks installed — the shipped default —
            # mask_for() short-circuits on an empty dict and this branch is
            # not taken: byte-identical to the fork.
            mask = virtual_gain_mask.mask_for(self.id)
            if mask is not None:
                if mask.shape[0] == frame.shape[0]:
                    np.multiply(frame, mask[:, np.newaxis], frame)
                else:
                    # Never resample: a stretched gain is a wave at the
                    # wrong wavelength, which is worse than no wave.
                    virtual_gain_mask.note_length_mismatch(
                        self.id, int(mask.shape[0]), int(frame.shape[0])
                    )
        return frame

    def activate(self):
        if not self._devices:
            error = f"Virtual {self.id}: Cannot activate, no configured device segments"
            _LOGGER.warning(error)
            raise RuntimeError(error)
        if not self._active_effect:
            error = f"Virtual {self.id}: Cannot activate, no configured effect"
            _LOGGER.warning(error)
            raise RuntimeError(error)

        if hasattr(self, "_thread"):
            self._thread.join()

        if not self._active:
            self._active = True
            try:
                self.activate_segments(self._segments)
            except Exception as e:
                # Broadened from ValueError-only (activation-pass-abort
                # class, spectra-crystal-darkfault 2026-08-13): a device's
                # activate() raising anything else used to escape this
                # virtual's activate() entirely, which (called from the
                # per-virtual loop in Virtuals.create_from_config) could
                # abort activation of every virtual still to come. This
                # virtual still ends up marked active with its render thread
                # started below — its own freshness/liveness check is what
                # catches a segment that never actually came up.
                _LOGGER.error("%s", e)
            self._os_active = False

        # self.thread_function()

        self._thread = threading.Thread(
            name=f"Virtual: {self.id}", target=self.thread_function
        )
        self._thread.start()
        self._ledfx.events.fire_event(
            VirtualPauseEvent(self.id, not self._active)
        )
        # self._task = self._ledfx.loop.create_task(self.thread_function())
        # self._task.add_done_callback(lambda task: task.result())
        self._ledfx.virtuals.check_and_deactivate_devices()

    def deactivate(self):
        self._active = False
        self._os_active = False
        if hasattr(self, "_thread"):
            self._thread.join()
        self.deactivate_segments()
        self._ledfx.events.fire_event(
            VirtualPauseEvent(self.id, not self._active)
        )
        self._ledfx.virtuals.check_and_deactivate_devices()

    # @lru_cache(maxsize=32)
    # def _normalized_linspace(self, size):
    #     return np.linspace(0, 1, size)

    # def interp_channel(self, channel, x_new, x_old):
    #     return np.interp(x_new, x_old, channel)

    # # TODO cache this!
    # # need to be able to access pixels but not through args
    # # @lru_cache(maxsize=8)
    # def interpolate(self, pixels, new_length):
    #     """Resizes the array by linearly interpolating the values"""
    #     if len(pixels) == new_length:
    #         return pixels

    #     x_old = self._normalized_linspace(len(pixels))
    #     x_new = self._normalized_linspace(new_length)

    #     z = np.apply_along_axis(self.interp_channel, 0, pixels, x_new, x_old)
    #     return z

    def _compile_shape(self):
        """Parse this virtual's shape_map config into a CompiledShape (or None
        when unset/invalid) and rebuild the resample tables. Never raises —
        a bad persisted map logs and falls back to unmapped behavior."""
        text = (self._config.get("shape_map") or "").strip()
        if not text:
            self._shape = None
            self._resample = None
            return
        try:
            from fx import shapemap

            self._shape = shapemap.parse(text)
        except Exception as e:
            _LOGGER.warning(
                "Virtual %s: shape_map failed to compile (%s) — resampling off",
                self.id, e,
            )
            self._shape = None
            self._resample = None
            return
        self._compile_resample_tables()

    def _compile_resample_tables(self):
        """Build the per-LED gather tables from the compiled shape. Guarded:
        if the virtual's current segments differ from the map-derived ones,
        resampling is disabled (never mis-scatter to wrong device indices).
        Swapped by single reference assignment — flush() takes a local ref."""
        shape = self._shape
        if shape is None:
            self._resample = None
            return
        if self._segments and [list(s) for s in self._segments] != \
                [list(s) for s in shape.segments]:
            _LOGGER.warning(
                "Virtual %s: segments differ from shape_map — resampling "
                "disabled until they are re-synced (apply the map via "
                "/api/virtuals/%s/shape)", self.id, self.id,
            )
            self._resample = None
            return
        try:
            from fx import shapemap

            g = shapemap.build_gather(shape)
        except Exception as e:
            _LOGGER.warning(
                "Virtual %s: shape gather build failed (%s)", self.id, e
            )
            self._resample = None
            return
        self._resample = {
            "device_id": shape.device_id,
            "dst": np.arange(shape.n_leds, dtype=np.int32),
            "idx": g["idx"],
            "w": g["w"],
            "live": g["live"],
            "idx1": g["idx1"],
        }

    def _wants_lattice_exact(self) -> bool:
        """True when the active (or transitioning) effect draws pixel-exact on
        the device lattice — resampling would soften it, so flush falls back
        to identity sampling for the whole frame."""
        for e in (self._active_effect, self._transition_effect):
            if e is not None and getattr(e, "lattice_exact", False):
                return True
        return False

    def _flush_shape_resample(self, pixels, rs):
        """Shape-mapped flush: kernel-resample the rendered frame onto the
        shape's LEDs (or identity-sample for lattice-exact effects), then
        scatter to the device. Fully vectorized — ~0.1 ms for 976 LEDs vs
        1-4 ms of the per-segment Python loop it replaces."""
        device = self._ledfx.devices.get(rs["device_id"])
        if device is None or not device.is_active():
            return
        # Oneshots apply to the full frame pre-gather so their spatial window
        # semantics match the rendered image (the simple path mutates the
        # frame through slice views the same way).
        for oneshot in self._oneshots:
            oneshot.apply(pixels, 0, len(pixels))
        if self._wants_lattice_exact():
            out = pixels[rs["idx1"]]
        else:
            G = pixels[rs["idx"]]                       # (N, K, 3)
            avg = np.einsum("nk,nkc->nc", rs["w"], G)   # area-weighted mean
            b = float(self._config.get("shape_resample_blend", 0.35))
            if b <= 0.0:
                out = avg
            else:
                mx = np.where(rs["live"][:, :, None], G, 0.0).max(axis=1)
                out = mx if b >= 1.0 else (1.0 - b) * avg + b * mx
        device.update_pixels(self.id, [(out, rs["dst"])])

    def flush(self, pixels=None):
        """
        Flushes the provided data to the devices.
        """
        if pixels is None:
            pixels = self.assembled_frame

        # Where we update oneshots
        oneshot_index = 0
        while oneshot_index < len(self._oneshots):
            oneshot = self._oneshots[oneshot_index]
            oneshot.update()
            if not oneshot.active:
                self._oneshots.remove(oneshot)
            else:
                oneshot_index += 1

        if self._config["mapping"] == "span":
            # In span mode we can calculate the final pixels once for all segments
            pixels = self._effective_to_physical_pixels(pixels)

        debug_track = (
            self._active_effect
            and self._active_effect.logsec
            and self._active_effect.logsec.diag
        )

        if debug_track:
            flush_start = time.perf_counter()

        # Choose flush path based on shape-map / complex_segments configuration

        rs = self._resample
        if (
            rs is not None
            and self._config.get("shape_resample", True)
            and self._config["mapping"] == "span"
            and not self._calibration
        ):
            self._flush_shape_resample(pixels, rs)
        elif (
            self.complex_segments
            and self._config["mapping"] == "span"
            and self._device_remap
            and not self._calibration
        ):
            self._flush_complex_segments(pixels)
        else:
            self._flush_simple_segments(pixels)

        if debug_track:
            flush_time = time.perf_counter() - flush_start
            self._debug_flush_total += flush_time
            self._debug_flush_frames += 1

            current_time = time.perf_counter()
            if current_time - self._debug_last_report >= 1.0:
                avg_flush_ms = (
                    self._debug_flush_total / self._debug_flush_frames * 1000.0
                )
                Teleplot.send(f"flush_{self.id}:{avg_flush_ms}")
                self._debug_last_report = current_time
                self._debug_flush_total = 0.0
                self._debug_flush_frames = 0

    def _flush_simple_segments(self, pixels):
        """
        Simple flush using segment-by-segment processing.
        Handles calibration, span mode, and copy mode.
        """
        for device_id, segments in self._segments_by_device.items():
            data = []
            device = self._ledfx.devices.get(device_id)
            if device is not None:
                if device.is_active():
                    if self._calibration:
                        # Reset color sequence for each device to maintain consistency
                        self._calibration_cache.reset_color_sequence()
                        self.render_calibration(
                            data, device, segments, device_id
                        )
                    elif self._config["mapping"] == "span":
                        for (
                            start,
                            stop,
                            step,
                            device_start,
                            device_end,
                            offset,
                        ) in segments:
                            seg = pixels[start:stop:step]
                            # Where we override segment
                            for oneshot in self._oneshots:
                                oneshot.apply(seg, start, stop)
                            if offset:
                                seg = np.roll(seg, offset, axis=0)
                            data.append((seg, device_start, device_end))
                    elif self._config["mapping"] == "copy":
                        for (
                            start,
                            stop,
                            step,
                            device_start,
                            device_end,
                            offset,
                        ) in segments:
                            target_physical_len = device_end - device_start + 1
                            target_effect_len = (
                                self._get_effective_pixel_count(
                                    target_physical_len
                                )
                            )
                            # In copy mode, we need to scale the effect and afterwards expand the
                            # pixel groups separately for every segment, because pre-calculating once
                            # and scaling would lead to incorrect pixel group lengths.
                            seg = interpolate_pixels(
                                pixels, target_effect_len
                            )[::step]
                            seg = self._effective_to_physical_pixels(
                                seg, target_physical_len
                            )
                            for oneshot in self._oneshots:
                                oneshot.apply(seg, start, stop)
                            if offset:
                                seg = np.roll(seg, offset, axis=0)
                            data.append((seg, device_start, device_end))
                    device.update_pixels(self.id, data)

    def _flush_complex_segments(self, pixels):
        """
        Optimized flush using precompiled device remap for complex virtuals.
        Uses scatter-mode with numpy fancy indexing for 13x performance gain.
        """
        for device_id, remap in self._device_remap.items():
            device = self._ledfx.devices.get(device_id)
            if device is not None and device.is_active():
                # Use precompiled indices for fast pixel mapping
                src_indices = remap["src"]
                dst_indices = remap["dst"]

                if len(src_indices) > 0:
                    # Extract pixels using fancy indexing
                    seg = pixels[src_indices]

                    # Apply oneshots to the entire device pixel set
                    # Virtual range spans from min to max of src_indices
                    for oneshot in self._oneshots:
                        virtual_start = int(src_indices.min())
                        virtual_end = int(src_indices.max())
                        oneshot.apply(seg, virtual_start, virtual_end)

                    # Use new scatter mode: send pixels with dst indices
                    data = [(seg, dst_indices)]

                    device.update_pixels(self.id, data)

    def render_calibration(self, data, device, segments, device_id):
        """
        Renders the calibration data to the virtual output
        """

        # set data to black for full length of led strip allow other segments to overwrite
        data.append(
            (
                self._calibration_cache.black_color,
                0,
                device.pixel_count - 1,
            )
        )

        # For complex_segments, use simple solid color fill for better performance
        # Otherwise use optimized batch pattern generation (shared timer call)
        if self.complex_segments:
            for _, _, step, device_start, device_end, _offset in segments:
                color = self._calibration_cache.get_next_color()
                segment_length = device_end - device_start + 1
                pattern = np.tile(color, (segment_length, 1))
                data.append((pattern, device_start, device_end))
        else:
            # Collect all segment data for batch processing
            batch_data = []
            device_positions = []
            for _, _, step, device_start, device_end, _offset in segments:
                color = self._calibration_cache.get_next_color()
                segment_length = device_end - device_start + 1
                batch_data.append((color, segment_length, step))
                device_positions.append((device_start, device_end))

            # Generate all patterns with one shared timer call
            patterns = self._calibration_cache.get_pattern_batch(batch_data)

            # Append patterns to data
            for pattern, (device_start, device_end) in zip(
                patterns, device_positions
            ):
                data.append((pattern, device_start, device_end))

        # render the highlight
        if self._hl_state and device_id == self._hl_device:
            color = self._calibration_cache.white_color
            hl_length = self._hl_end - self._hl_start + 1

            # For complex_segments, use simple solid color fill for better performance
            # Otherwise use optimized cached pattern generation
            if self.complex_segments:
                pattern = np.tile(color, (hl_length, 1))
            else:
                pattern = self._calibration_cache.get_pattern(
                    color,
                    hl_length,
                    self._hl_step,
                )

            data.append((pattern, self._hl_start, self._hl_end))

    def add_oneshot(self, oneshot: Oneshot):
        if not self._active:
            return False

        oneshot.pixel_count = self.pixel_count
        oneshot.init()
        with self.lock:
            self._oneshots.append(oneshot)
        return True

    @property
    def name(self):
        return self._config["name"]

    @property
    def max_brightness(self):
        return self._config["max_brightness"] * 256

    @property
    def active(self):
        return self._active

    @property
    def streaming(self):
        return self._streaming

    @active.setter
    def active(self, active):
        active = bool(active)
        if active and not self._active:
            self.activate()
        if not active and self._active:
            self.deactivate()
        self._active = active

    @property
    def id(self) -> str:
        """Returns the id for the virtual"""
        return getattr(self, "_id", None)

    @property
    def segments(self):
        return self._segments

    @property
    def oneshots(self):
        return self._oneshots

    @cached_property
    def _segments_by_device(self):
        """
        List to help split effect output to the correct pixels of each device
        """
        data_start = 0
        segments_by_device = {}
        for segment in self._segments:
            device_id = segment[0]
            device_start = segment[1]
            device_end = segment[2]
            inverse = segment[3]
            offset = segment[4] if len(segment) > 4 else 0
            segment_width = device_end - device_start + 1

            # Skip gap devices - they are placeholders for empty space
            # But still advance data_start to consume those pixels from the virtual's buffer
            device = self._ledfx.devices.get(device_id)
            if is_gap_device(device):
                data_start += segment_width
                continue

            if not inverse:
                start = data_start
                stop = data_start + segment_width
                step = 1
            else:
                start = data_start + segment_width - 1
                stop = None if data_start == 0 else data_start - 1
                step = -1
            segment_info = (
                start,
                stop,
                step,
                device_start,
                device_end,
                offset,
            )
            if device_id in segments_by_device.keys():
                segments_by_device[device_id].append(segment_info)
            else:
                segments_by_device[device_id] = [segment_info]
            data_start += segment_width
        return segments_by_device

    @cached_property
    def _devices(self):
        """
        Return an iterable of the device object of each segment of the virtual
        """
        return list(
            self._ledfx.devices.get(device_id)
            for device_id in {segment[0] for segment in self._segments}
            if not device_id.startswith("gap-")
            and self._ledfx.devices.get(device_id) is not None
        )

    @cached_property
    def refresh_rate(self):
        if not self._devices:
            return False
        return min(device.max_refresh_rate for device in self._devices)

    @cached_property
    def pixel_count(self):
        if self._config["mapping"] == "span":
            total = 0
            for segment in self._segments:
                start_pixel, end_pixel = segment[1], segment[2]
                # Include ALL pixels, even gap devices
                # Gap pixels are rendered but not displayed - they create empty space in the layout
                total += end_pixel - start_pixel + 1
            return total
        elif self._config["mapping"] == "copy":
            if self._segments:
                # For copy mode, use the maximum segment size (including gaps)
                all_segments = [
                    (segment[2] - segment[1] + 1)
                    for segment in self._segments
                ]
                return max(all_segments) if all_segments else 0
            else:
                return 0

    def update_effect_config(self, effect, config_override=None):
        """
        Update the effect configuration of a virtual
        Handle both an active effect and the effects history

        Args:
            effect (Effect): The effect object containing the updated configuration.
            config_override (dict, optional): Persist this config instead of
                effect.config. Used when a param tween is in flight so the
                backing store reflects the TARGET end-state, not the
                mid-interpolation value the live effect currently holds.

        Returns:
            None
        """
        config = config_override if config_override is not None else effect.config
        # Store as both the active effect to protect existing code, and one of effects
        self.virtual_cfg.setdefault("effects", {})
        self.virtual_cfg["effects"][effect.type] = {
            "type": effect.type,
            "config": config,
        }
        self.virtual_cfg.setdefault("effect", {})
        self.virtual_cfg["effect"] = {
            "type": effect.type,
            "config": config,
        }
        self.virtual_cfg["last_effect"] = effect.type

    def get_effects_config(self, effect_type):
        """
        Search the virtuals effects config backing store and return its config if found

        Args:
            effect_type: String name for effect to recover

        Returns:
            effect config or empty dict {}
        """
        return (
            self.virtual_cfg.get("effects", {})
            .get(effect_type, {})
            .get("config", {})
        )

    @staticmethod
    def schema() -> vol.Schema:
        """returns the schema for the object"""
        return Virtual.CONFIG_SCHEMA

    @property
    def config(self) -> dict:
        """Returns the config for the object"""
        return getattr(self, "_config", None)

    def update_config(self, config):
        self.config = config

    @config.setter
    def config(self, new_config):
        """Updates the config for an object"""
        if self._config is not None:
            _config = {**self._config, **new_config}
        else:
            _config = new_config

        _config = self.CONFIG_SCHEMA(_config)
        reactivate_effect = False
        mapping_changed = False

        if hasattr(self, "_config"):
            if _config["mapping"] != self._config["mapping"]:
                self.invalidate_cached_props()
                reactivate_effect = True
                mapping_changed = True

            if (
                _config["transition_mode"] != self._config["transition_mode"]
                or _config["transition_time"]
                != self._config["transition_time"]
            ):
                self.frame_transitions = self.transitions[
                    _config["transition_mode"]
                ]
                if self._ledfx.config["global_transitions"]:
                    for virtual_id in self._ledfx.virtuals:
                        if virtual_id == self.id:
                            continue
                        virtual = self._ledfx.virtuals.get(virtual_id)
                        if hasattr(virtual, "frame_transitions"):
                            virtual.frame_transitions = virtual.transitions[
                                _config["transition_mode"]
                            ]
                            virtual._config["transition_time"] = _config[
                                "transition_time"
                            ]
                            virtual._config["transition_mode"] = _config[
                                "transition_mode"
                            ]
                        else:
                            _LOGGER.info(
                                "virtual of %s has no transitions", virtual_id
                            )
            if (
                "frequency_min" in new_config.keys()
                or "frequency_max" in new_config.keys()
            ):
                # Validate, adjust, and update frequency range
                self._validate_and_set_frequency_range(_config)

                # Clear cached effect properties so the changes take effect
                if self._active_effect is not None:
                    if hasattr(
                        self._active_effect, "clear_melbank_freq_props"
                    ):
                        self._active_effect.clear_melbank_freq_props()

            if self._active_effect is not None:
                # if a virtual level config change impacts a 2d effect layout, then trigger an init
                if (
                    _config["rows"] != self._config["rows"]
                    or _config["rotate"] != self._config["rotate"]
                ):
                    if hasattr(self._active_effect, "set_init"):
                        self._active_effect.set_init()

                if _config["grouping"] != self._config["grouping"]:
                    # The effect needs to be reactivated later after the config has been applied
                    reactivate_effect = True
                    self.invalidate_cached_props()

        # force rotate to 0 if this is a 1d virtual
        if _config["rows"] <= 1:
            _config["rotate"] = 0

        dark_lock_turned_on = _config.get("dark_lock", False) and not (
            self._config or {}
        ).get("dark_lock", False)
        old_shape_map = (self._config or {}).get("shape_map", "")

        setattr(self, "_config", _config)

        # Dark lock flipped on → black out the running effect's background
        # immediately (background-only update: applied in place, no effect
        # recreation). Unlocking restores nothing by itself — the client
        # re-sends its colors on the next fire.
        if dark_lock_turned_on and self._active_effect is not None:
            try:
                self._active_effect.update_config(
                    {"background_color": "#000000", "background_brightness": 0.0}
                )
            except Exception:
                _LOGGER.exception(
                    "dark_lock: failed to clamp active effect on %s", self.id
                )

        old_complex_segments = self.complex_segments
        self.complex_segments = _config.get("complex_segments", False)

        # Recompile remap if complex_segments changed OR if mapping changed while complex_segments is True
        if old_complex_segments != self.complex_segments or (
            self.complex_segments and mapping_changed
        ):
            self._compile_device_remap()

        # Shape map changed → recompile shape + resample tables (reference
        # swap; safe against the flush thread). Blend/enable flags are read
        # from _config at flush time, no recompile needed.
        if _config.get("shape_map", "") != old_shape_map:
            self._compile_shape()

        self._ledfx.events.fire_event(
            VirtualConfigUpdateEvent(self.id, self._config)
        )

        if reactivate_effect:
            self._reactivate_effect()

    @cached_property
    def effective_pixel_count(self):
        """The number of pixels to calculate by effects.

        Can be less than the number of physical pixels (:attr:`~pixel_count`) when
        pixel grouping (:attr:`~group_size`) is activated.
        """
        return self._get_effective_pixel_count(self.pixel_count)

    @cached_property
    def group_size(self):
        """The number of physical pixels to group into virtual effect pixels."""
        grouping = self._config["grouping"]

        if grouping is None or grouping < 1:
            return 1

        return grouping

    def _get_effective_pixel_count(self, physical_pixel_count):
        """Calculates the number of effective pixels for a given number of physical pixels, considering pixel grouping."""
        return int(np.ceil(physical_pixel_count / self.group_size))

    def _effective_to_physical_pixels(
        self, effective_pixels, pixel_count=None
    ):
        """Projects an array of effective pixels into an array of pixels for physical rendering, considering pixel grouping."""
        if self.group_size <= 1:
            return effective_pixels

        if not pixel_count:
            pixel_count = self.pixel_count

        effective_pixels = np.repeat(
            effective_pixels, self.group_size, axis=0
        )[:pixel_count, :]

        return effective_pixels

    @property
    def rows(self) -> int:
        """
        Property that returns the number of rows from the configuration.
        Returns:
            int: The number of rows specified in the configuration.
        """
        return self._config["rows"]

    @rows.setter
    def rows(self, rows: int) -> None:
        """
        Sets the number of rows in the configuration.

        If the number of rows passed is less than 1, it will be set to 1.

        Args:
            rows (int): The number of rows to set in the configuration.
        """
        self._config["rows"] = max(1, rows)


class Virtuals:
    """Thin wrapper around the device registry that manages virtuals
    Enforce as a singleton so that there is only one instance of this class"""

    PACKAGE_NAME = "fx.virtuals"
    _paused = False
    # there can be only one!
    _instance = None

    def __new__(cls, *args, **kwargs):
        """Override the __new__ method to enforce a singleton pattern"""
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self, ledfx):
        # Always update the reference to the current LedFx core instance.
        # Virtuals is implemented as a singleton and may be instantiated
        # multiple times across different LedFxCore lifecycles; binding
        # _ledfx unconditionally ensures we reference the correct
        # Devices/Events registries when restoring from config.
        self._ledfx = ledfx

        if not hasattr(self, "_initialized"):  # Ensure one-time init
            self._initialized = True
            self._virtuals = {}
            self._paused = False

            def cleanup_effects(e):
                self.fire_all_fallbacks()
                self.clear_all_effects()

            self._ledfx.events.add_listener(
                cleanup_effects, Event.LEDFX_SHUTDOWN
            )

    #: SpotFX deviation #32 — the write a BLACKOUT load installs instead of
    #: the stored effect.  Deliberately the SAME shape
    #: `spectra/services/room_mapping.py` writes for its own dark step
    #: (MAP_EFFECT_TYPE + BLACK, brightness 0), so "the room is dark" means
    #: one thing in this codebase rather than two.
    BLACKOUT_EFFECT_TYPE = "singleColor"
    BLACKOUT_EFFECT_CONFIG = {"color": "#000000", "brightness": 0.0,
                              "background_brightness": 0.0}

    def create_from_config(self, config, pause_all=False, blackout=False,
                           only_active=None, blackout_scope=None):
        """Realize the stored virtuals.

        `blackout_scope` is SpotFX deviation #112 (HOUS-319-1 revision
        round 3, item C) and it exists for ONE caller: the HELD ROOM'S
        QUIET REDARKEN (spectra/services/night_held_dark.py). Given a set
        of virtual ids, `blackout` applies ONLY to a virtual IN that set —
        every virtual OUTSIDE it loads its ORDINARY stored effect and
        ACTIVATES normally (never held back the way `only_active` holds a
        virtual back), so its backing devices keep being streamed to for
        the whole redarkened window. This is deliberately different from
        `only_active`/blackout's existing combination, which this same
        caller used before round 3: there, an out-of-scope virtual was
        "loaded but never activated" — its devices got no frames at all,
        which is fine for a device that just holds whatever it was last
        sent, but a WLED's own REALTIME TIMEOUT (2.5-50s on the fixtures
        read for HOUS-319-3) then lapses with no new frame arriving and the
        WLED falls back to ITS OWN stored preset/effect — a second,
        uncorrected visible change, worse than the one the redarken exists
        to avoid, for the rest of a night the house layer spends in
        standby (item 3). `blackout_scope` keeps every out-of-scope
        fixture's realtime stream alive on its ordinary look instead.

        `None` (every other caller, including this same caller's own
        fallback when a night's scope cannot be resolved) is
        byte-identical to before this parameter existed: `blackout`, if
        set, applies to everyone.

        `only_active` is SpotFX deviation #36 and it exists for ONE caller:
        a SCOPED TAKE (spectra/services/take_scope.py).  Given a set of
        virtual ids, every virtual NOT in it is loaded exactly as a virtual
        whose stored `active` is false already loads — segments restored,
        stored effect instantiated, `set_effect(activate=False)`, no render
        thread — so it never activates, never registers segments, and
        therefore NEVER ACTIVATES ITS BACKING DEVICES.  That last clause is
        the whole point: a device is only ever activated by a virtual
        activating on it (`Virtual.activate_segments`), so holding a virtual
        back is how a take reaches one fixture and provably not another.

        IT IS A LOAD-TIME DECISION, NOT A CONFIG EDIT — the same discipline
        as `blackout` above.  `virtual_cfg` is untouched, nothing persists,
        and a held-back virtual is resumed at any time by the ordinary
        `set_virtual_active(vid, True)` the capture path already uses for
        its substitutes.  `None` (every other caller) is byte-identical to
        before this parameter existed.

        `blackout` is SpotFX deviation #32 and it exists for ONE caller:
        the SELF-TAKING NIGHT's quiet take (spectra/services/night_take.py).
        A take-back normally restores each virtual's STORED effect, which is
        whatever last painted his room — so the room comes up LIT, which at
        1am is the whole failure the quiet take exists to avoid.  Under
        `blackout` every virtual that would have restored an effect gets a
        BLACK one instead: same virtual, same segments, same
        `activate=stored_active` semantics (deviation #29's ordering fix is
        untouched), same render thread, same VIRTUAL_UPDATE freshness the
        activation gate verifies against — but the first frame it ever
        flushes, and every frame after it, is zeros.

        IT IS A LOAD-TIME SUBSTITUTION, NOT A CONFIG EDIT.  `virtual_cfg` is
        left exactly as it was read, so nothing persists: a `save_config()`
        firing later (a capture run's own effects PUT does) still writes his
        stored effect for every virtual this load blacked out and never
        touched.  Blacking the config out instead would come up dark tonight
        and dark on every ordinary take-back afterwards.

        WHY NOT `pause_all`: pausing suppresses the flush, so no frame is
        written at all — the fixture holds whatever it was last sent rather
        than being driven to black, and the freshness signal the activation
        gate reads goes silent.  "Held black" and "never written to" are
        different states and only one of them is provable at the light.
        """
        # Named record of every virtual whose stored effect did not end up
        # driving it, keyed by virtual id.  Read by the liveness surface
        # (spectra/services/live_host.py) so "not active" can say WHY
        # instead of guessing.  Reset per load, like the registry itself.
        self.restore_failures = {}
        #: The virtuals this load blacked out, for the caller to report.
        #: Empty on every ordinary load.
        self.blacked_out = []
        #: SpotFX deviation #36: the virtuals a SCOPED load deliberately did
        #: not activate.  Empty unless `only_active` was given.  Named so a
        #: caller can report what a scoped take held back rather than
        #: leaving it to be inferred from an absence.
        self.held_back = []
        #: SpotFX deviation #112: the virtuals a scoped blackout left on
        #: their STORED effect (outside `blackout_scope`) instead of
        #: holding back or blacking out.  Empty unless `blackout_scope`
        #: was given.
        self.kept_on_stored_effect = []

        for virtual_cfg in config:
            _LOGGER.debug("Loading virtual from config: %s", virtual_cfg)
            new_virtual = self._ledfx.virtuals.create(
                id=virtual_cfg["id"],
                config=virtual_cfg["config"],
                is_device=virtual_cfg["is_device"],
                auto_generated=virtual_cfg["auto_generated"],
                ledfx=self._ledfx,
            )

            # set the virtual up to have a reference into the cfg directly, so elsewhere we do not have to discover it
            # used for effect, effects, last_effect etc
            new_virtual.virtual_cfg = virtual_cfg

            # Update virtual_cfg with validated config in case initialization adjusted frequencies
            virtual_cfg["config"] = new_virtual.config

            if "segments" in virtual_cfg:
                try:
                    new_virtual.update_segments(virtual_cfg["segments"])
                except vol.MultipleInvalid as e:
                    self._record_restore_failure(
                        virtual_cfg["id"],
                        (virtual_cfg.get("effect") or {}).get("type"),
                        f"segment schema rejected the stored segments "
                        f"({type(e).__name__}: {e}) — effect not restored",
                    )
                    continue
                except (RuntimeError, ValueError) as e:
                    self._record_restore_failure(
                        virtual_cfg["id"],
                        (virtual_cfg.get("effect") or {}).get("type"),
                        f"failed to restore segments ({type(e).__name__}: "
                        f"{e}) — effect not restored",
                    )
                    continue

            # Pre-check: skip effect restore if the virtual has no valid
            # device segments.  This prevents a ValueError crash when a
            # poisoned config (e.g. virtual whose device was deleted) is
            # loaded at startup.
            stored_effect_type = (virtual_cfg.get("effect") or {}).get("type")
            # Stored `active` is authoritative over whether the RESTORE may
            # activate.  Absent means "no opinion recorded" — keep the
            # historical behaviour (activate), which is what every
            # pre-`active`-key config relied on.
            stored_active = bool(virtual_cfg.get("active", True))
            # SpotFX deviation #36: a scoped take holds every out-of-scope
            # virtual back at exactly the point a stored `active: false`
            # already holds one back, so there is one code path and not two.
            held_back = (only_active is not None
                         and virtual_cfg["id"] not in only_active)
            if held_back:
                if stored_active:
                    self.held_back.append(virtual_cfg["id"])
                stored_active = False

            # SpotFX deviation #112: under a SCOPED blackout, `blackout`
            # narrows to just this virtual — everyone else keeps its own
            # stored effect (and activates normally) instead of either
            # blacking out or being held back.
            this_blackout = (virtual_cfg["id"] in blackout_scope
                             if blackout_scope is not None else blackout)
            if (blackout_scope is not None and not this_blackout
                    and not held_back and stored_active):
                self.kept_on_stored_effect.append(virtual_cfg["id"])

            if "effect" in virtual_cfg and not new_virtual._devices:
                self._record_restore_failure(
                    virtual_cfg["id"],
                    stored_effect_type,
                    "no device segments — skipped effect restore to avoid "
                    "a startup crash",
                )
            elif "effect" in virtual_cfg:
                try:
                    # SpotFX deviation #32: under blackout the STORED effect
                    # is not instantiated at all — a black one takes its
                    # place.  `virtual_cfg` is untouched either way, so the
                    # substitution lives only in this process's memory.
                    if this_blackout:
                        effect = self._ledfx.effects.create(
                            ledfx=self._ledfx,
                            type=self.BLACKOUT_EFFECT_TYPE,
                            config=dict(self.BLACKOUT_EFFECT_CONFIG),
                        )
                        # A HELD-BACK virtual is not "came up black" — it
                        # did not come up at all. Two different facts, and
                        # `held_back` above is the one that describes it.
                        if not held_back:
                            self.blacked_out.append(virtual_cfg["id"])
                    else:
                        effect = self._ledfx.effects.create(
                            ledfx=self._ledfx,
                            type=virtual_cfg["effect"]["type"],
                            config=virtual_cfg["effect"]["config"],
                        )
                    new_virtual.set_effect(effect, activate=stored_active)
                except vol.MultipleInvalid as e:
                    self._record_restore_failure(
                        virtual_cfg["id"],
                        stored_effect_type,
                        f"effect schema rejected the stored config "
                        f"({type(e).__name__}: {e})",
                    )
                except Exception as e:
                    # Any device-layer failure (a Hue handshake exception, a
                    # socket error, anything not RuntimeError/ValueError) used
                    # to escape this loop uncaught and abort every virtual
                    # still to come — the "activation-pass-abort" class
                    # (spectra-crystal-darkfault, 2026-08-13): one broken
                    # device stranded unrelated virtuals later in config
                    # order. One virtual's failure must never strand the
                    # rest — log it and keep going.
                    self._record_restore_failure(
                        virtual_cfg["id"],
                        stored_effect_type,
                        f"{type(e).__name__}: {e}",
                    )

            # This adds support for configs that are configured as paused
            # via the active key if it exists. Let the setter deal with it
            if "active" in virtual_cfg and not virtual_cfg["active"]:
                new_virtual.active = False

            # global pause is handled differently to virtual pause
            if pause_all:
                new_virtual._paused = True

            self._ledfx.events.fire_event(
                VirtualConfigUpdateEvent(
                    virtual_cfg["id"], virtual_cfg["config"]
                )
            )

        self._audit_restored_effects(config, only_active=only_active)

    # ── SpotFX deviation #29: a config load must never fail quietly ────────
    #
    # The whole point of this pair is that a stored effect which did not end
    # up driving its virtual is an ERROR someone can read, naming the
    # virtual, the stored effect type and the actual reason — not an INFO
    # table of False/False/False and a liveness line that guesses.

    def _record_restore_failure(self, virtual_id, effect_type, reason):
        """Record and SHOUT one virtual's failed effect restore."""
        if not hasattr(self, "restore_failures"):
            self.restore_failures = {}
        self.restore_failures[virtual_id] = reason
        _LOGGER.error(
            "EFFECT RESTORE FAILED at config load — virtual '%s', stored "
            "effect '%s': %s",
            virtual_id,
            effect_type or "<none stored>",
            reason,
        )

    def _audit_restored_effects(self, config, only_active=None):
        """After the whole config is loaded, VERIFY every virtual that the
        stored config says should be driving actually is.

        This is the catch-all the per-virtual handlers above cannot be: a
        restore can succeed on its own turn and still be undone LATER in the
        same load by a virtual further down the config — a device virtual
        activating evicts every external virtual streaming to that device
        (`Device.add_segments_batch`).  That is precisely how a copy-mapped
        virtual sitting in front of a device whose own device-virtual loads
        after it went dark on every cold start with nothing above INFO to
        show for it.  Reading the end state back is the only check that
        cannot be fooled by a step that looked fine when it ran.
        """
        for virtual_cfg in config:
            if not virtual_cfg.get("active"):
                continue
            virtual_id = virtual_cfg["id"]
            if only_active is not None and virtual_id not in only_active:
                # SpotFX deviation #36: held back ON PURPOSE by a scoped
                # take.  Not driving is the INTENDED outcome here, so
                # shouting about it would turn every scoped take into a
                # page of ERRORs and bury a real restore failure among
                # them.  What was held back is reported by the caller, off
                # `self.held_back`.
                continue
            if virtual_id in getattr(self, "restore_failures", {}):
                continue  # already named, loudly, above
            effect_type = (virtual_cfg.get("effect") or {}).get("type")
            virtual = self._virtuals.get(virtual_id)
            if virtual is None:
                reason = "virtual missing from the registry after load"
            elif virtual.active_effect is None:
                reason = "no effect instance on the virtual after load"
            elif not virtual.active:
                reason = (
                    "restored but NOT ACTIVE after load — something later in "
                    "the config load deactivated it (a device virtual "
                    "activating evicts external virtuals on its device); it "
                    "holds an effect object but runs no render thread, so "
                    "writes to it land on nothing"
                )
            else:
                continue
            self._record_restore_failure(virtual_id, effect_type, reason)

    def schema(self):
        return Virtual.CONFIG_SCHEMA

    def create(self, id=None, *args, **kwargs):
        """Creates a virtual"""

        # Find the first valid id based on what is already in the registry
        dupe_id = id
        dupe_index = 1
        while id in self._virtuals.keys():
            id = f"{dupe_id}-{dupe_index}"
            dupe_index = dupe_index + 1

        # Create the new virtual and validate the schema.
        _config = kwargs.pop("config", None)
        _is_device = kwargs.pop("is_device", False)
        _auto_generated = kwargs.pop("auto_generated", False)

        if _config is not None:
            _config = Virtual.CONFIG_SCHEMA(_config)
            obj = Virtual(config=_config, *args, **kwargs)
        else:
            obj = Virtual(*args, **kwargs)

        # Attach some common properties
        setattr(obj, "_id", id)
        setattr(obj, "is_device", _is_device)
        setattr(obj, "auto_generated", _auto_generated)

        # Store the object into the internal list and return it
        self._virtuals[id] = obj
        return obj

    def destroy(self, id):
        if id not in self._virtuals:
            raise AttributeError(
                ("Object with id '{}' does not exist.").format(id)
            )
        del self._virtuals[id]

    def __iter__(self):
        return iter(self._virtuals)

    def values(self):
        return self._virtuals.values()

    def clear_all_effects(self):
        for virtual in self.values():
            virtual.clear_frame()

    def fire_all_fallbacks(self):
        for virtual in self.values():
            virtual.set_fallback()

    def pause_all(self):
        self._paused = not self._paused
        for virtual in self.values():
            virtual._paused = self._paused
        self._ledfx.events.fire_event(GlobalPauseEvent(self._paused))

    def get(self, *args):
        return self._virtuals.get(*args)

    @classmethod
    def get_virtual_ids(cls):
        """
        Returns a list of all virtual IDs in the registry.
        """
        instance = cls._instance
        if instance is None or not hasattr(instance, "_virtuals"):
            return []
        return list(instance._virtuals.keys())

    @classmethod
    def get_virtual_names(cls):
        """
        Returns a list of all virtual names in the registry.
        """
        instance = cls._instance
        if instance is None or not hasattr(instance, "_virtuals"):
            return []
        return [virtual.name for virtual in instance._virtuals.values()]

    def reset_for_core(self, ledfx):
        """Reset internal singleton state for a new LedFxCore instance.

        This encapsulates the previous ad-hoc clearing of private
        attributes so callers don't mutate internals directly.
        """
        # Rebind to the new core instance
        self._ledfx = ledfx

        # Ensure registry exists and is empty
        if not hasattr(self, "_virtuals"):
            self._virtuals = {}
        else:
            try:
                self._virtuals.clear()
            except Exception:
                self._virtuals = {}

        # Reset pause state and any cached flags
        self._paused = False

        # Register cleanup listener on the new core's event bus.
        # The previous listener was registered on the old core; it's
        # acceptable to leave it attached to the old core's Events
        # instance (it will be triggered when that core shuts down).
        def cleanup_effects(e):
            self.fire_all_fallbacks()
            self.clear_all_effects()

        try:
            self._ledfx.events.add_listener(
                cleanup_effects, Event.LEDFX_SHUTDOWN
            )
        except Exception:
            # Be defensive: don't crash if events shape differs
            pass

    def check_and_deactivate_devices(self):
        """
        Checks all active virtuals and segments to compile a list of active devices,
        then deactivates any active devices not in that list.

        This process ensures that devices are only deactivated if no virtual or segment
        is using them, which is especially relevant during virtual or segment deactivation
        or reconfiguration.

        It also walks through all virtuals, if they are in the active devices list, but not active, they will be marked as streaming

        Note: This is a relatively expensive operation but only runs when a virtual
        is deactivated or segments are modified.
        """

        active_devices = set()
        for virtual in self.values():
            if virtual.active:
                for segment in virtual.segments:
                    device_id = segment[0]
                    active_devices.add(device_id)

        for device in self._ledfx.devices.values():
            if device.id not in active_devices and device.is_active():
                _LOGGER.info(
                    "Deactivating device %s as it is not in use by any active virtuals",
                    device.id,
                )
                device.deactivate()

        # go through each device in the registry and work out its streaming state
        # if it has segments, but its paired virtual is not active, then it should it must be streaming
        _LOGGER.info(
            "-------------------------------------------------------------------------------"
        )
        _LOGGER.info(
            "Virtual                       is_device                    Active    Streaming "
        )
        _LOGGER.info(
            "-------------------------------------------------------------------------------"
        )

        for virtual_id in self._ledfx.virtuals:
            virtual = self._ledfx.virtuals.get(virtual_id)

            virtual._streaming = (
                virtual_id in active_devices and not virtual.active
            )

            _LOGGER.info(
                "%-29s %-29s%-10s%-10s",
                virtual_id,
                virtual.is_device,
                virtual.active,
                virtual.streaming,
            )
        _LOGGER.info("Active Devices: %s", active_devices)


def virtual_id_validator(virtual_id: str) -> str:
    """
    Support an empty validator function for static voluptuous validation.
    Allows any string value in the schema, as substantiated before virtuals
    are created

    Args:
        virtual_id (str): the virtual ID to validate

    Returns:
        str: the validated virtual ID
    """
    return virtual_id


def apply_config_to_active_effects(
    virtuals,
    config_updates: dict,
    target_ids: set | None = None,
) -> tuple[int, int]:
    """Apply *config_updates* to every active effect on the given virtuals.

    For each virtual the function:
    1. Skips virtuals not in *target_ids* (when provided).
    2. Skips virtuals without an active effect or with a ``DummyEffect``.
    3. Filters *config_updates* against the effect's schema and
       ``HIDDEN_KEYS``, resolving ``"toggle"`` for boolean keys.
    4. Calls ``update_config`` / ``update_effect_config``.

    Args:
        virtuals: iterable of ``Virtual`` instances (e.g. ``ledfx.virtuals.values()``).
        config_updates: key/value pairs to push into each compatible effect.
        target_ids: when not ``None``, only update virtuals whose ``.id``
            is in this set.

    Returns:
        ``(updated, skipped)`` counts.
    """
    updated = 0
    skipped = 0

    for virtual in virtuals:
        if target_ids is not None and virtual.id not in target_ids:
            continue

        eff = getattr(virtual, "active_effect", None)
        if eff is None or isinstance(eff, DummyEffect):
            continue

        # Get effect schema and hidden keys
        try:
            schema = type(eff).schema().schema
            hidden_keys = getattr(eff, "HIDDEN_KEYS", []) or []
        except Exception:
            schema = {}
            hidden_keys = []

        # Normalise schema keys (handle vol.Optional/Required wrappers)
        normalized_keys = set()
        for schema_key in schema.keys():
            if hasattr(schema_key, "schema"):
                normalized_keys.add(schema_key.schema)
            else:
                normalized_keys.add(str(schema_key))

        # Build per-effect update
        effect_config_update = {}
        for key, value in config_updates.items():
            if key not in normalized_keys:
                continue
            if key in hidden_keys:
                continue

            # Handle toggle for boolean keys
            if value == "toggle" and key in ("flip", "mirror"):
                current_value = getattr(eff, "_config", {}).get(key, False)
                effect_config_update[key] = not current_value
            else:
                effect_config_update[key] = value

        if not effect_config_update:
            skipped += 1
            continue

        try:
            eff.update_config(effect_config_update)
            virtual.update_effect_config(eff)
            updated += 1
        except Exception as exc:
            _LOGGER.warning(
                "Failed to update config on virtual %s: %s",
                getattr(virtual, "id", "?"),
                exc,
            )
            skipped += 1

    return updated, skipped
