"""
SpotFX — Application configuration.
All values can be overridden via .env file.
"""
from pydantic_settings import BaseSettings, SettingsConfigDict
from pathlib import Path

BASE_DIR = Path(__file__).parent
PROFILES_DIR = BASE_DIR / "storage" / "profiles"
AUDIO_SHAPES_DIR = BASE_DIR / "storage" / "audio_shapes"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # ── Spotify ──────────────────────────────────────────────────────────────
    # Uses SPOTIPY_ prefix — matches spotipy's own env var names so that
    # SpotifyOAuth will also auto-detect them if needed.
    spotipy_client_id: str = ""
    spotipy_client_secret: str = ""
    spotipy_redirect_uri: str = "http://127.0.0.1:8000/api/spotify/callback"
    # The capture account's own sign-in (api/spotify_capture.py, G2): its own
    # redirect URI on the same developer app, so it never lands in the main
    # account's token.
    spotipy_capture_redirect_uri: str = "http://127.0.0.1:8000/api/spotify/capture/callback"
    # Comma-separated list of Spotify Connect device names SpotFX reacts to.
    spotify_device_name: str = "Serenity"

    @property
    def spotify_device_names(self) -> list[str]:
        """spotify_device_name split on commas, trimmed, empties dropped."""
        return [n.strip() for n in self.spotify_device_name.split(",") if n.strip()]

    # ── LedFX ────────────────────────────────────────────────────────────────
    # THE SEPARATE LEDFX PROGRAM IS RETIRED (the Admiral, 2026-12-24: "we
    # don't ever use the old spotfx world or old ledfx, only spectra"), and
    # `api/ledfx_client.py` can no longer write anywhere — its ownership gate
    # sheds every call by construction. These values are what remains: the
    # base URL that inert transport still builds its httpx clients against,
    # and the one knob the test harness repoints (tests/conftest.py's
    # `fresh_ledfx_client`) to stand a fake server up in front of it. There is
    # no user-facing setting for them any more (the Settings page's LedFX
    # host/port card went with the program), and nothing in SPECTRA reads
    # them. The `LEDFX_HOST`/`LEDFX_PORT`/`LEDFX_BASE_URL` env vars still
    # parse so an existing .env does not fail to load.
    ledfx_base_url: str = ""        # e.g. http://127.0.0.1:8888
    ledfx_host: str = "http://localhost"
    ledfx_port: int = 8888

    @property
    def ledfx_url(self) -> str:
        """Resolved base URL for the inert legacy transport (above)."""
        if self.ledfx_base_url:
            return self.ledfx_base_url.rstrip("/")
        return f"{self.ledfx_host}:{self.ledfx_port}"

    # ── fx (vendored render pipeline) — SPECTRA Stage 1 ─────────────────────
    # OFF: every ledfx_client call goes over HTTP to the external LedFX
    # service (production default). ON: api/ledfx_client._request() routes to
    # the in-process facade (fx/facade.py) and no LedFX HTTP I/O happens.
    # Stage 1 scope: the switch exists for the headless test bed only — do
    # not enable against live hardware; coexistence with the running LedFX
    # service (Hue DTLS + DDP single-sender exclusivity) is Stage 2+ work.
    fx_in_process: bool = False
    # Config dir for the in-process pipeline (fx config.json + assets/).
    # Never point this at the live LedFX ~/.ledfx directory.
    fx_config_dir: str = "storage/fx"

    # ── Ambient Mode ──────────────────────────────────────────────────────────
    # Front-page / HA toggle: switch a device category to a static, full-brightness
    # color (via Hue REST) and drop those devices from music triggers. The on/off
    # flag itself lives on AppState (persisted like dinner_party_mode); these are
    # the configurable target + color the toggle applies.
    ambient_target_category: str = ""        # device-category id or name to switch
    ambient_color_mode: str = "white"        # "white" (kelvin) | "color" (hex)
    ambient_color: str = "#ffffff"           # hex, used when ambient_color_mode == "color"
    ambient_kelvin: int = 2700               # used when ambient_color_mode == "white"
    ambient_brightness: int = 100            # 1..100 percent
    ambient_wake_scene: str = "wake-hues"    # LedFX scene fired on disable to restart the Hue stream ("" = off)
    ambient_transition_s: float = 1.5        # ambient-off fade: Hue REST dynamics duration toward the wake color before unfreezing (0 = instant)
    ambient_fade_brightness: int = 35        # brightness % the off-fade lands on before the entertainment stream takes over
    ambient_catchup_s: float = 8.0           # after the wake scene, tween the Hue virtual's effect back to the pre-wake (current music) look over this long (0 = jump at next trigger)

    # ── Dark / Light display mode ─────────────────────────────────────────────
    # The global on/off state lives on AppState.display_mode (TopBar toggle,
    # persisted like dinner_party_mode); these configure what the modes DO.
    # Light mode: background applied to affected devices whose Color Set entry
    # doesn't set its own bg_color / background_brightness.
    display_light_bg_color: str = "#201830"      # hex
    display_light_bg_brightness: float = 0.3     # 0..1
    # Shielded devices keep their authored backgrounds — never forced black by
    # dark mode, never given the default light background. Categories are
    # device-category NAMES (resolved to virtuals at fire time) plus explicit
    # virtual ids. Default: Singles always keep a background.
    display_shield_categories: list = ["Singles"]
    display_shield_virtuals: list = []

    # ── App ───────────────────────────────────────────────────────────────────
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    # SPECTRA runs as its OWN process (spectra.service, python -m spectra) so
    # this app's interpreter bursts can never stall her render threads (the
    # 2026-08-13 frame-rate diagnosis). This is where services/spectra_proxy
    # forwards /spectra/* — must match the SPECTRA_PORT env of spectra.service.
    spectra_port: int = 8010

    # ── Guest source (Snapcast Guest / AirPlay streams) ──────────────────────
    # When someone plays to the librespot "Serenity Guest" Connect device or
    # the AirPlay target, their session is invisible to the Spotify Web API.
    # services/guest_source polls snapserver's JSON-RPC instead and drives the
    # engine in simple-triggerless mode for the duration (see that module).
    guest_source_enabled: bool = True
    snapcast_rpc_url: str = "http://127.0.0.1:1780/jsonrpc"
    # Snapcast stream ids treated as guest sources, in priority order.
    guest_streams: list = ["Guest", "AirPlay"]
    guest_poll_interval_s: float = 5.0
    # Assumed track length when snapserver has no duration metadata — only
    # bounds how far ahead interval triggers are generated; a title change
    # regenerates them anyway.
    guest_default_duration_ms: int = 20 * 60 * 1000

    # ── Latency / timing ──────────────────────────────────────────────────────
    # Milliseconds between audio playback and Spotify timestamp
    audio_latency_ms: int = 1000
    # Positive = trigger earlier, negative = trigger later
    ledfx_trigger_buffer_ms: int = 250
    # Global default ramp duration for brightness/effect param changes; 0 = instant
    smooth_ramp_ms: int = 500
    # Charge/Lull/Drop phase ramps: how long each phase's build takes on the
    # phase-capable LedFX effects (phase_progress tweens 0→1 over this, so the
    # charge maxes exactly at the ramp end). Drop stays short — it's the snap.
    phase_charge_ramp_ms: int = 4000
    phase_lull_ramp_ms: int = 2500
    phase_drop_ramp_ms: int = 400
    # Scene group the fixed Drop event falls back to: current scene already a
    # member → clean transition (adopt the group + refresh its color set);
    # otherwise fire a random member. "" = use the scene_group named "Drop".
    # Per-trigger override: MusicTrigger.drop_scene_group_override.
    drop_scene_group_id: str = ""
    # Prefer LedFX server-side param interpolation (one PUT + transition_ms) over
    # the client-side 40fps PUT loop, when the connected LedFX advertises support
    # (GET /api/info → features.param_transition). Kill-switch: set False to force
    # the legacy client-side ramps. Effective only when LedFX actually supports it.
    server_side_tween: bool = True
    # How colour/gradient transitions travel: True = rotate around the hue
    # wheel (HSV shortest arc — red→cyan sweeps through magenta/blue or
    # yellow/green instead of desaturating through grey), False = straight
    # RGB lerp (legacy). Applies to both the server-side tween and the
    # legacy client-side ramp loop.
    hue_blend_transitions: bool = True

    # ── Write verification (non-ramping reconciliation) ────────────────────────
    # After a morph step's non-ramping writes (effect switch, colors incl. the
    # third/accent sparks_color, instant numerics), read the affected virtuals
    # back and re-issue any value that didn't land — guards against dropped/
    # coalesce-overwritten PUTs and LedFX re-filling power.sparks_color white on
    # an effect switch. Set False to disable the readback entirely.
    verify_nonramping_writes: bool = True
    verify_settle_ms: int = 20    # wait after bus-drain before the readback GET
    verify_timeout_ms: int = 60   # best-effort cap; fall through rather than stall the fire

    # ── Polling intervals (ms) ─────────────────────────────────────────────────
    poll_interval_playing_ms: int = 5000
    poll_interval_paused_ms: int = 10000
    poll_interval_idle_ms: int = 30000   # idle > 10 min
    poll_interval_end_song_ms: int = 500  # max burst near end of song
    poll_end_song_burst_duration_ms: int = 3000  # how long to burst at end
    poll_start_burst_duration_ms: int = 4000  # burst after new song detected
    # When the remaining time to song-end is less than this, drop to the
    # end-song fast poll rate. Wider than poll_end_song_burst_duration_ms
    # because mix-playlist transitions flip the URI well before the
    # song would have ended naturally.
    pretransition_burst_window_ms: int = 8000

    # ── UI / timeline ─────────────────────────────────────────────────────────
    timeline_update_interval_ms: int = 250
    builder_zoom_window_s: int = 20        # default zoom window in seconds
    builder_future_buffer_s: int = 5       # future audio shape lookahead

    # ── Audio shape display scales (persisted, adjustable in builder) ─────────
    shape_scale_overall: float = 1.0   # multiplies all layers before normalisation
    shape_scale_total: float = 1.0
    shape_scale_bass: float = 1.0
    shape_scale_mid: float = 1.0
    shape_scale_high: float = 1.0

    # ── Audio capture ─────────────────────────────────────────────────────────
    audio_sample_rate: int = 44100
    audio_chunk_size: int = 512
    # "default" uses system default; set to specific device name/index for Pi snapclient
    audio_input_device: str = "default"
    # 0 = unlimited; stop analysis after this many songs captured per session
    audio_analysis_max_songs: int = 0
    # Maximum allowed gap between consecutive audio samples; larger gaps discard the shape
    audio_max_gap_ms: int = 200
    # Always-on PCM ring buffer depth (seconds). Held in memory continuously so
    # force-recapture mode can backfill song-start audio that played before the
    # URI-change handler realized a new song started. Memory cost at 44.1kHz
    # mono float32: ~5.3 MB for 30s.
    pcm_ring_buffer_seconds: int = 30

    # ── Recapture self-correction (services/capture_alignment.py) ─────────────
    # After a force-recapture commits, the timebase shift between the old and
    # new capture is measured (multi-band NCC of the stored npz signals) and
    # triggers + learned xcorr offsets migrate by that shift so they keep
    # firing at the same musical moments.
    realign_enabled: bool = True
    realign_search_ms: int = 6000        # max |shift| searched between captures
    realign_window_s: float = 20.0       # per-probe template width (seconds)
    realign_min_r: float = 0.6           # min per-window correlation to trust
    realign_single_window_min_r: float = 0.75  # stricter when only one window fits
    realign_agree_ms: int = 120          # max spread between the probe windows' shifts
    realign_apply_min_ms: int = 40       # |shift| below this: offsets migrate, triggers stay put

    # ── Audio shape display averages ──────────────────────────────────────────
    # Sliding-window average width for the smoothed overlay lines (ms)
    shape_average_window_ms: int = 500

    # ── Mark detection tuning ─────────────────────────────────────────────────
    # Quiet zone: rolling window for "recent average" energy comparison (seconds)
    quiet_baseline_window_s: int = 20
    # Quiet zone: minimum sustained quiet duration before a mark is placed (ms)
    quiet_min_duration_ms: int = 1500

    # ── Shape save threshold ───────────────────────────────────────────────────
    # Minimum fraction of song duration captured before shape is saved (0.0–1.0)
    audio_shape_min_capture_pct: float = 0.80

    # ── Auto-offset detection ─────────────────────────────────────────────────
    # Bass onset must exceed this multiple of the 1-second rolling mean
    auto_offset_spike_threshold: float = 6
    # Lookback window for computing the onset baseline (ms)
    auto_offset_lookback_ms: int = 500
    # Isolation check: preceding window that must be clear of comparable hits (ms)
    auto_offset_isolation_ms: int = 500
    # Spike must be this × the max of the isolation window to be considered isolated
    auto_offset_isolation_ratio: float = 2.0
    # Search window in stored shape around estimated song position (±ms)
    auto_offset_search_window_ms: int = 500
    # How far before the target (in frame time) we will accept an onset.
    # Prevents firing on beats that precede the target spike.
    # E.g. 300ms means we only fire if frame.timestamp_ms >= target_ms - 300.
    auto_offset_pre_gate_ms: int = 5000
    # Give up auto-offset detection after this many ms of listening
    auto_offset_timeout_ms: int = 60000
    # ── Auto-offset relaxed fallback (applied when strict pass finds nothing) ──
    # Multiplier applied to auto_offset_spike_threshold on the relaxed pass.
    # 0.7 → threshold drops from 2.5 to 1.75 — accepts subtler onsets.
    auto_offset_relax_threshold: float = 0.5
    # Multiplier applied to auto_offset_isolation_ratio on the relaxed pass.
    # 0.65 → isolation drops from 2.0 to 1.3 — allows less-isolated spikes.
    auto_offset_relax_isolation: float = 0.9
    # Multiplier applied to auto_offset_isolation_ms on the relaxed pass.
    # 0.5 → look-back window shrinks from 800ms to 400ms — fewer preceding beats disqualify a spike.
    auto_offset_relax_isolation_ms: float = 0.5
    # Live onset-ratio must be at least this fraction of the stored shape onset-ratio.
    # Filters false triggers whose onset strength doesn't match the target spike.
    # Volume-invariant: both sides are rms_low / local_baseline_mean.
    # Set to 0.0 to disable the check.
    auto_offset_onset_ratio_min: float = 0.80

    # ── Cross-correlation window selection ────────────────────────────────────
    xcorr_window_size_ms: int = 5000          # width of each analysis window (ms)
    xcorr_max_test_gap_ms: int = 15000        # max gap (prev window end → next window start)
    xcorr_starting_threshold: float = 0.15    # min difficulty to accept a window (except early mandate)
    xcorr_global_threshold: float = 0.50      # min Pearson r to accept a measurement
    xcorr_max_windows: int = 10               # cap on total windows per song
    xcorr_min_early_windows: int = 3          # mandate: at least N windows in first 20s
                                              # (round 6: bumped 2→3 to compensate for retiring
                                              # the rise-detector anchor — more early sweep
                                              # windows give the cluster gate enough data to
                                              # confirm or reject the song-start lock)
    xcorr_csv_logging: bool = False           # DIAGNOSTIC CSV — write per-play CSV log
                                              # (off by default — the per-band detail sweep
                                              # doubles xcorr CPU; flip on only when tuning)
    # Lock-and-stop: halt this play's xcorr loop once the engine has snapped
    # at high Q with several agreeing windows. The trailing windows would
    # only ratify the existing lock — burning worker-thread CPU on
    # diminishing returns. Tune `xcorr_lock_q` down for stricter locks (more
    # confident before halting) or `xcorr_lock_agree_windows` up to require
    # broader cross-window agreement.
    xcorr_lock_q: float = 0.70                # engine play-best-Q threshold to consider "locked"
                                              # 0.55 was too eager — a single high-r sweep
                                              # window (sometimes a beat-tile twin) could
                                              # snap the engine to the wrong offset and
                                              # then lock-and-stop halted xcorr before more
                                              # windows could correct the bad lock. 0.70
                                              # requires a confident match before halting.
    xcorr_lock_agree_windows: int = 3         # weighted confirmation_shifts within tol of best_offset
    # Mix-aware search range: total search window per side =
    #   xcorr_search_ms_base + max(0, captured_duration - polled_duration) + xcorr_cut_buffer_ms
    # The buffer absorbs small inaccuracies in capture vs. poll duration; the
    # delta term grows the search when a Spotify mix transition has trimmed the
    # song's reported duration. Per-Set-List override on Setlist.xcorr_cut_buffer_ms.
    xcorr_search_ms_base: int = 2000
    xcorr_cut_buffer_ms: int = 1500           # was 5000 — that bloated search to ±7s on
                                              # zero-cut songs, ~720 score_at calls per
                                              # fire even when r=0.15 (clear miss).
                                              # 1500 keeps plenty of slack while halving
                                              # the per-fire CPU on the common case.
    # When the search range exceeds this width (one-sided), tighten thresholds
    # to reject ambiguous matches: raise acceptance to >=0.55 r and require
    # top1-top2 r margin >= 0.08.
    xcorr_wide_threshold_ms: int = 4000
    xcorr_wide_min_r: float = 0.50  # was 0.55 — too strict, save-gate handles noise downstream
    xcorr_wide_top1_margin: float = 0.08
    # Above this single-window r, skip the margin (twin-peak) gate — strong
    # peaks shouldn't be discarded just because periodic music produces
    # near-twin coincidences.
    xcorr_high_confidence_r: float = 0.65  # was 0.70
    # Beat-twin rejection. When a per-window xcorr's best peak has a competitor
    # within `xcorr_beat_twin_margin` r at exactly ±1..4 beats (using librosa
    # tempo), the window is genuinely ambiguous between beat-aligned offsets
    # and we reject it. Mirrors the anchor's beat-twin penalty so both
    # calibrators agree on what counts as ambiguous in periodic music.
    xcorr_beat_twin_margin: float = 0.10
    # Single-window high-r escape hatch for the disk-save gate. When the cluster
    # gate (xcorr_save_min_confirm) doesn't fire because no second window
    # confirms, allow a save anyway if this *one* window has very high r AND
    # quality. Justified because the squared-signal correlator + beat-twin
    # gate make r ≥ xcorr_single_window_save_r false matches very rare.
    xcorr_single_window_save_r: float = 0.78
    xcorr_single_window_save_q: float = 0.70
    # Round 8: far-jump tier — when a proposed single-window save is more than
    # `xcorr_far_jump_ms` away from the sweep's current converged best offset,
    # require much stronger evidence before committing. Local refinements
    # stay easy; section-twin section-coincidences at +/-5s away from the
    # truth need to clear a high bar. Closes Pepas (+5200) / Contra (-2275)
    # / 7vFKcXQ (-1875) holes from round 7.
    xcorr_single_window_save_far_r: float = 0.90
    xcorr_single_window_save_far_q: float = 0.85
    # Round 9: dropped 2000 → 1000 to catch Bad Con Nicky's 1150ms shift that
    # slipped under the old gate. Pairs with the engine-snap stickiness gate
    # (engine_snap_far_jump_ms below) so disk and engine paths agree on what
    # "far" means.
    xcorr_far_jump_ms: int = 1000
    # Round 8: OLD-aware displacement floor. When OLD r ≥ xcorr_old_correlating_floor,
    # the loaded baseline is structurally agreeing with this window, so a NEW
    # candidate at a different offset must beat OLD by at least
    # xcorr_old_correlating_margin r-units before it's allowed to displace.
    # Section-twins in periodic music score r=0.85-0.95 against the wrong
    # alignment; without this floor they easily clear the 0.10 default
    # threshold and override correct locks (Pepas, Contra, 7vFKcXQ).
    xcorr_old_correlating_floor: float = 0.50
    xcorr_old_correlating_margin: float = 0.20
    # Anti-correlated baseline rescue threshold. When the stored offset shows
    # OLD r<0 across 3+ consecutive windows, the loaded baseline is provably
    # wrong for this play; lower the cluster save requirement so a single
    # sweep window plus the anchor's weight (or two weak sweep windows) can
    # fire the save and unstick the song.
    xcorr_save_min_confirm_anti: float = 1.5
    # Coarse-then-fine: coarse step (ms) and number of top candidates to refine.
    xcorr_coarse_step_ms: int = 100
    xcorr_top_k_refine: int = 3
    # FFT fast-NCC sweep (Phase 2): exact Pearson r at EVERY 25ms shift in one
    # fftconvolve pass — no coarse-step aliasing — plus full peak-landscape
    # gates (min-separation top1-top2 margin; comb/periodicity beat-twin
    # detection that needs no librosa tempo). Coarse+fine path retained as
    # fallback while False.
    xcorr_fft_enabled: bool = False
    xcorr_peak_min_sep_ms: int = 350       # peaks closer than this are one peak
    xcorr_peak_top_k: int = 5              # peaks kept in the landscape
    xcorr_comb_min_strength: float = 0.35  # autocorr(r) ratio to flag periodicity
    xcorr_comb_lag_min_ms: int = 250       # comb-period search range
    xcorr_comb_lag_max_ms: int = 1500
    # Evidence accumulation (Phase 3): sum difficulty-weighted r(offset)
    # curves across windows; disk saves fire on the accumulated function's
    # dominant peak instead of the discrete cluster votes. Beat-twins win
    # single windows by chance but wash out across windows. Requires
    # xcorr_fft_enabled (needs full landscapes).
    xcorr_accum_enabled: bool = False
    xcorr_accum_lock_mass: float = 1.6     # min accumulated mass to save
    xcorr_accum_dominance: float = 0.5     # min mass1−mass2 (≥350ms apart)
    # Progressive early matching (Phase 3): from ~2.5s of capture, slide the
    # whole live take so far across the stored shape every ~1.5s until the
    # first planned window completes. Locks well before the 9s+ earliest
    # window; quiet intros simply retry (CV gate) instead of being skipped.
    # Replaces the pre-flight [0–8s] window injection when enabled.
    xcorr_progressive_enabled: bool = False
    xcorr_progressive_start_ms: int = 2500
    xcorr_progressive_interval_ms: int = 1500
    xcorr_progressive_min_r: float = 0.65
    xcorr_progressive_dominance: float = 0.12
    xcorr_progressive_min_cv: float = 0.25
    # Search escalation ladder (Phase 4): narrow (centered on the slot's
    # history ± observed cut-in) → wide (today's mix-aware formula) → global
    # (±30s) — escalating only when the current stage finds nothing, so the
    # wide ranges' false-positive surface is paid only when needed. Requires
    # xcorr_fft_enabled. Always-wide proved dangerous on self-similar songs.
    xcorr_search_ladder_enabled: bool = False
    xcorr_search_narrow_ms: int = 2500
    xcorr_search_global_ms: int = 30000
    xcorr_ladder_escalate_after: int = 2   # consecutive empty windows → next stage
    # Soft history prior (Phase 4): a small Gaussian mass at the slot median
    # in the evidence accumulator. Bounded well below the lock mass so two
    # agreeing fresh windows always out-vote history; breaks twin ties.
    xcorr_prior_bonus_mass: float = 0.3
    xcorr_prior_sigma_ms: int = 400
    # First-play-in-Set-List bias seeding from Setlist.recent_offset_deltas.
    xcorr_setlist_bias_enabled: bool = True
    # Persist directly-observed blend cut-in points (offset ≥ this) on the
    # slot as observed_cut_in_ms; next play's narrow stage centers there.
    xcorr_cut_in_record_min_ms: int = 3000
    # Phase 5: continuous mismatch monitor + spike-targeted re-locking. ON by
    # default (whole-song safety net; per-check math is sub-ms). After
    # lock-and-stop / queue drain the loop enters monitor-only mode instead
    # of closing the capture: a rolling fit check every interval; on
    # confirmed mismatch a dynamic window at the strongest live-vs-saved
    # residual spike is swept through ALL existing gates (the monitor never
    # saves directly), the ladder escalates, and the planned sweep resumes.
    xcorr_monitor_enabled: bool = True
    xcorr_monitor_interval_ms: int = 2000
    xcorr_monitor_span_ms: int = 4000
    xcorr_monitor_min_r: float = 0.20
    xcorr_monitor_confirm_checks: int = 3   # bench: 2 caused recovery churn on noisy content
    xcorr_monitor_max_recoveries: int = 2
    xcorr_monitor_spike_lookback_ms: int = 15000
    xcorr_monitor_spike_halfwin_ms: int = 2500
    xcorr_monitor_demote_q: float = 0.40
    xcorr_monitor_accum_decay: float = 0.5
    # Keep searching (2026-09-15, the Admiral: "if it has low confidence, it
    # should keep spike detection on to try to get better"). When the planned
    # windows run out WITHOUT a hard lock, the play no longer stops: it keeps
    # placing one spike-targeted window every interval through the ordinary
    # per-window gates, and hands off to the post-lock path the moment one
    # locks. It gives up — and only then reads as failed — after give_up_ms of
    # song without a single usable measurement, in the song's last 30s (where
    # no window is ever planned), after give_up_ms of song in which every
    # window the envelope clip refused against an unchanging engine offset,
    # or at once for a user-verified offset.
    # services/xcorr_sweep.py KeepSearching is the binding statement. A play
    # that locks never reaches it. False = the old stop-at-queue-drain exit.
    xcorr_keep_searching_enabled: bool = True
    xcorr_keep_searching_interval_ms: int = 5000
    xcorr_keep_searching_give_up_ms: int = 45000
    # End-of-play WHOLE-SONG CHECK (data/lock-investigation/report.md §5.4/§8
    # rec. 1; the Admiral's call 2026-10-13, option A — correct automatically).
    # After a play that did not hard-lock (and every `locked_every`-th play
    # that did; 0 = never after a lock), the play's own captured audio is
    # voted over ±15 s of the whole song and, when one offset wins clearly and
    # beats the saved one, the stored offset is corrected so the next play
    # starts there. services/whole_song_check.py is the binding statement;
    # every check lands in storage/whole_song_checks.json (Timing page).
    # Editable on the Timing page, by PUT /api/lock-history/whole-song/settings
    # and by Sonic.
    xcorr_whole_song_enabled: bool = True
    xcorr_whole_song_min_windows: int = 15
    xcorr_whole_song_min_vote_fraction: float = 0.70
    xcorr_whole_song_min_r: float = 0.80
    xcorr_whole_song_min_r_margin: float = 0.15
    xcorr_whole_song_min_move_ms: int = 750
    xcorr_whole_song_locked_every: int = 4
    # The three PROVENANCE gates (Dopamine, 2026-12-01 — the whole-song check
    # wrote a 5.85 s Spotify start-stall into his store as an offset). They
    # ask whether the PLAY could testify at all, not how strong its vote was;
    # services/whole_song_check.py's "THE PROVENANCE GATES" is the binding
    # statement. max_clock_skew_ms is deliberately min_move_ms: a capture-clock
    # skew smaller than the smallest correction this check makes cannot
    # explain one. It needs SPECTRA's player clock (services/
    # player_boundary.py reads it best-effort; no reading = no gate).
    xcorr_whole_song_max_clock_skew_ms: int = 750
    xcorr_whole_song_min_play_fraction: float = 0.75
    xcorr_whole_song_blend_requires_lock: bool = True
    # Never re-save a capped value over a stronger repeated measurement
    # (report rec. 4, the Ponle Dembow path): when this many windows of the
    # play found ONE other offset scoring higher r than the value about to be
    # saved — and the sweep's gates refused to move to it — the save is
    # withheld and the stored offset left for the whole-song check. 0 = off.
    xcorr_withhold_resave_min_repeats: int = 3
    # Phase 6: capture-gap rejection. A window (or monitor rolling check)
    # whose live span contains a consecutive-frame gap larger than this is
    # discarded/neutralized — np.interp would otherwise bridge the hole with
    # fabricated samples and score the window on invented data. Distinct from
    # audio_max_gap_ms (recorder, whole-shape discard). ~17 native frames.
    xcorr_window_max_gap_ms: int = 200
    # Phase 7 (prototype): continuous opportunistic re-lock. Today the
    # progressive matcher stops at the first planned window, so on a blended
    # playlist — where the contaminated intro doesn't correlate and the
    # historical seed is often wrong (cut-in varies per play) — the engine
    # rides the wrong seed until a sparse mid/late planned window happens to
    # land on clean audio (observed: 170s+). With this on, progressive keeps
    # probing recent audio every interval through the whole sweep and snaps
    # the ENGINE the moment clean audio gives a confident match (disk-save
    # path unchanged; keeps the seed meanwhile per design).
    xcorr_continuous_relock_enabled: bool = False
    # Song-start sniff: fire a dedicated start-window xcorr after this much
    # accumulated live audio at song load.
    xcorr_start_sniff_ms: int = 5000

    # ── Systemic starting-offset learner ───────────────────────────────────────
    # A single device-wide bias capturing the COMMON timing component of recent
    # confirmed locks — the slice no per-song baseline or per-Set-List delta
    # corrected. It exists for pipeline-level latency shifts (Spotify restart,
    # snapclient reconnect) that move EVERY song by a similar amount. Layered on
    # top of per-song / per-Set-List resolution as a cold-start aid only; this
    # play's own re-lock overrides it. See services/systemic_offset.py. OFF by
    # default — inert (bias 0) until enabled.
    systemic_offset_enabled: bool = False
    # Only feed confident saves into the learner (a shaky lock shouldn't teach
    # the whole catalogue).
    systemic_offset_min_quality: float = 0.55
    # Reinforcement decay: each residual's weight halves every this-many hours,
    # so a long idle gap collapses confidence and a fresh session re-earns trust.
    systemic_offset_half_life_h: float = 3.0
    # Residuals older than this are culled entirely.
    systemic_offset_max_age_h: float = 24.0
    # Decayed sample mass at which the count component of confidence saturates
    # (~3 recent quality-1.0 locks → full count trust).
    systemic_offset_full_mass: float = 3.0
    # Agreement gate: weighted MAD (spread) of residuals at/above which the
    # agreement component of confidence falls to 0 — scattered residuals across
    # songs produce no bias even if there are many of them.
    systemic_offset_spread_tol_ms: int = 1500
    # Don't apply the bias below this confidence (avoids micro-jitter on thin
    # or disagreeing evidence).
    systemic_offset_min_confidence: float = 0.25
    # Hard clamp on the applied bias magnitude.
    systemic_offset_max_bias_ms: int = 5000
    # Rolling residual history cap.
    systemic_offset_sample_cap: int = 40

    # ── Early-feature anchor alignment ─────────────────────────────────────────
    # At capture time we scan the first `anchor_scan_window_ms` for steep RMS
    # rises and pick the most-unique candidates. At song start the live capture
    # is matched against those candidates to snap-align before the per-window
    # sweep runs.
    # Round 7: rise-detector anchor reinstated as a cold-start fallback. The
    # actual gate is per-Set-List `coarse_locked` (set on `setlist_offsets[id]`):
    # when False (no save has fired for this slot, OR `anti_corr_count >= 3`),
    # anchor runs as a safety net at song start. When True (a confirmed save
    # exists), sweep alone handles calibration. This global flag is a master
    # override; flip to False to disable anchor everywhere regardless of slot
    # state.
    anchor_enabled: bool = True
    anchor_scan_window_ms: int = 90000        # offline scan covers first 90s — wider pool
                                              # ensures candidates are spread across the song,
                                              # not clustered near the start where mix lag and
                                              # transitions can disqualify them all
    anchor_template_radius_ms: int = 1000     # ± slice for template (1s either side of rise)
    anchor_min_uniqueness: float = 0.15       # offline candidate accept threshold (best - second)
    anchor_min_rise_ratio: float = 1.4        # rise magnitude vs local baseline
    anchor_max_candidates: int = 8            # how many to store per song (paired with the
                                              # 90s scan, gives 8 well-spread chances for the
                                              # online matcher to find ≥2 agreeing candidates)
    anchor_search_radius_ms: int = 5000       # ± window during live match
    anchor_min_match_q: float = 0.30          # online match accept threshold (r × uniqueness)
    # Hard floor on the match's raw correlation. Beat-tile false matches in
    # periodic music can score r≈0.75–0.80 against the wrong beat; raising
    # this threshold rejects those and lets the per-window sweep handle them.
    # Confirmed-good matches (CANCIÓN, BAD CON NICKY in mixed playlist) score
    # r≈0.85–0.95, well above the floor.
    anchor_min_match_r: float = 0.75
    # Cross-candidate validation. Single-candidate high-r matches in periodic
    # music can be off by 1-4 beats. Requiring N candidates to agree on the
    # same offset within ±tolerance is much harder for beat-tile twins to
    # spoof: each candidate's twin sits at a different per-candidate shift,
    # so they don't all converge on the same wrong offset.
    anchor_min_agreeing_candidates: int = 2
    anchor_agree_tolerance_ms: int = 200
    # Skip the first `anchor_min_timestamp_ms` of every song in BOTH calibrators
    # (anchor candidate detection AND live-frame matching). Captured intros and
    # live intros frequently diverge due to mix variance / transition carryover,
    # so we don't trust the first few seconds for alignment.
    anchor_min_timestamp_ms: int = 5000

    # In-song engine drift cap. Once a song's baseline offset is loaded
    # (median of recent saves + perception trim), mid-play snaps in the
    # trigger engine are limited to within this many ms of that loaded value.
    # Bigger jumps are almost always beat-tile false matches. Disk writes are
    # NOT affected — large corrections still accumulate in history and shift
    # next play's median across plays. Set to 0 to disable.
    engine_in_song_drift_cap_ms: int = 2000
    # Drift cap bypass: snaps with quality at or above this threshold ignore
    # the cap. Beat-twin / ambiguous gates upstream make Q≥0.70 false matches
    # very rare, so a high-confidence correction is trusted to displace a
    # potentially-wrong loaded baseline.
    engine_drift_bypass_q: float = 0.70
    # Round 8: anti-correlated baseline drift-cap bypass requires this Q floor.
    # Previously, anti-corr unconditionally bypassed the cap; multiple plays
    # showed Q=0.55-0.79 anti-corr-bypass snaps overriding correct locks.
    # With this floor, only really-confident measurements (Q ≥ 0.85) are
    # trusted to far-jump even when the loaded baseline appears anti-correlated.
    engine_anti_corr_bypass_q: float = 0.85
    # Accumulated-evidence drift-cap bypass (the "recovered then snapped back"
    # fault, 2026-12-04 — data/offset-snapback/report.md). A `sweep-accum`
    # save has ALREADY passed the sweep's own disk gate: accumulated mass,
    # dominance, support ≥ 2 and a sanity r at the global threshold. When that
    # peak also carries STRONG support (at least this many agreeing windows)
    # and a sanity r at the whole-song confirmation bar
    # (`xcorr_whole_song_min_r`), the engine trusts it to cross the in-song
    # drift cap even though the accumulator's own Q (the sweep's best per-
    # window quality) sits below `engine_drift_bypass_q`. Per-window
    # ("sweep-window") and anchor saves keep the cap unchanged — on
    # 2026-12-04 those were the two refusals that were RIGHT.
    engine_accum_bypass_support: int = 3
    engine_accum_bypass_sanity_r: float = 0.80
    # Round 9: stickiness gate on the engine-snap path. A per-window measurement
    # whose offset is more than `engine_snap_far_jump_ms` away from the engine's
    # CURRENT offset (not the loaded baseline) is suppressed unless one of:
    # (a) a prior window in this play landed within ±xcorr_save_confirm_tol_ms
    #     of the new offset (cluster-style agreement),
    # (b) the new measurement clears `engine_snap_far_jump_q` on its own,
    # (c) cold-start with anti-corr baseline (loaded median provably wrong).
    # Closes the round-8 ping-pong observed on `3pm4Xtcs…` where four
    # mutually inconsistent offsets each beat the play-best in succession.
    engine_snap_far_jump_ms: int = 1000
    engine_snap_far_jump_q: float = 0.85

    # ── Librosa / WAV retention ───────────────────────────────────────────────
    # Max number of WAV files to keep for librosa re-analysis (0 = unlimited)
    audio_wav_max_songs: int = 2000

    # ── Librosa analysis tuning ───────────────────────────────────────────────
    # Section detection: novelty score threshold (0.0–1.0) a boundary must reach
    # to be counted as a new section. Higher = fewer, more confident splits
    # (e.g. 0.4). Lower = more splits, including subtle texture changes (e.g. 0.15).
    librosa_section_min_height: float = 0.2

    # Section detection: minimum number of beats that must separate two section
    # boundaries. Raise for coarser (longer) sections; lower for finer splits.
    librosa_section_min_beats: int = 8

    # Harmonic change detection: normalized chroma-distance threshold (0.0–1.0).
    # Higher = only large key/chord shifts reported (e.g. 0.6).
    # Lower = also catches subtle harmonic movement (e.g. 0.25).
    librosa_harmonic_min_height: float = 0.40

    # Harmonic change detection: minimum beats between two harmonic change points.
    # Increase to suppress rapid back-and-forth chord oscillations.
    librosa_harmonic_min_beats: int = 2

    # Full-spectrum onset detection: sensitivity delta above local baseline (librosa default ~0.07).
    # Lower = more onsets detected (catches subtle attacks); higher = only strong hits.
    # onset_detect normalizes the envelope 0-1 first, so delta is on a 0-1 scale.
    # Tuned via scripts/tune_onsets.py (2026-07): 0.12 cuts density ~35% vs 0.07
    # with better beat-grid precision.
    librosa_onset_delta: float = 0.12

    # Full-spectrum onsets: minimum gap between detected onsets (ms) and minimum
    # normalized envelope strength an onset must reach to be kept.
    librosa_onset_wait_ms: int = 50
    librosa_onset_min_strength: float = 0.10

    # HPSS margin for the percussive separation shared by the bass and snare
    # detectors (harmonic content like bass-guitar sustain is removed before
    # onset detection). >1 sharpens the split; <=1.0 disables HPSS.
    # Adds ~2-5 s per song to analysis (runs in the worker subprocess).
    librosa_hpss_margin: float = 3.0

    # Bass onset detection: upper frequency cutoff in Hz for the low-freq onset envelope.
    # 250 Hz captures kick and sub-bass; raise toward 500 Hz to include upper bass/toms.
    librosa_bass_fmax: int = 250

    # Bass onset detection: sensitivity delta (same scale as librosa_onset_delta).
    # Tuned via scripts/tune_onsets.py (2026-07): with HPSS margin 3.0 this
    # lands ~1.1 onsets/beat (vs ~2/beat legacy) at equal composite score.
    librosa_bass_onset_delta: float = 0.25

    # Bass onsets: minimum gap (ms) and normalized strength floor.
    # 60 ms keeps rapid build-up kick rolls visible (16ths at 100 BPM are
    # ~150 ms apart and rolls get faster near drops).
    librosa_bass_onset_wait_ms: int = 60
    librosa_bass_min_strength: float = 0.10

    # Snare onset detection: mel-band edges (Hz) for the mid-band percussive
    # envelope. Snares are a broadband burst with dominant 1.5-6 kHz energy;
    # hi-hats concentrate above ~6-8 kHz, so keeping fmax below that (plus the
    # strength floor) suppresses hat false-positives.
    # Tuned via scripts/tune_onsets.py (2026-07): delta 0.25 + wait 150 dominated
    # the grid; band edges were within noise, kept at 1.5-6 kHz for hat rejection.
    librosa_snare_fmin: int = 1500
    librosa_snare_fmax: int = 6000
    librosa_snare_onset_delta: float = 0.25
    librosa_snare_onset_wait_ms: int = 150
    librosa_snare_min_strength: float = 0.10

    # Per-beat score passes: the beat-bucket onset/bass/snare scores that feed
    # the embedded trigger generator are computed from a DENSE peak pick
    # (low delta, short wait, no floor) so rapid rolls aren't undercounted —
    # the displayed onset lists use the tuned sparse params above.
    librosa_score_delta: float = 0.10
    librosa_score_wait_ms: int = 30

    # Downbeat phase: which beat index (0–3) in a bar corresponds to beat 1.
    # -1 = auto-detect from onset strength (picks the phase whose beats have the
    #      strongest average onset — downbeats tend to land on hard kick/chord hits).
    # 0–3 = force a fixed phase (0 = current behavior, 1 = shift one beat forward, etc.)
    librosa_downbeat_phase: int = -1

    # ── Flare fill energy thresholds ──────────────────────────────────────────
    # Above flare_rms_high: flares are placed at the minimum gap (scene_gap_ms).
    # Below flare_rms_low:  flares are placed at the maximum gap (flare_max_gap_beats).
    # Linear interpolation between the two.
    flare_rms_high: float = 0.8
    flare_rms_low:  float = 0.2

    # Show advanced controls across all pages
    show_advanced: bool = False
    # Genre Blending — when ON, suppress song-start triggers if the previous song
    # ended naturally and the new song shares any genre with it.
    genre_blending_enabled: bool = True
    # Force Scene — when ON, every Scene Update fire (the moment SpotFX would
    # pick a new scene) reasserts the chosen scene instead (normal First/Rest
    # lanes), so the room stays on that scene. Flares still run against it.
    # Toggled from Now Playing.
    force_scene_enabled: bool = False
    force_scene_event_id: str = ""   # id of the scene_update event to hold
    # Suppress Triggers During Capture — when ON, the LedFX gate mutes trigger
    # writes while audio_shape_service is recording so capture doesn't compete
    # with LedFX writes. Turn OFF to let triggers fire during capture.
    suppress_triggers_during_capture: bool = True
    # Legacy Trigger Engine — retired 2026-08-20 (his ask: "retire the old
    # engine, but make sure i can bring it back"). OFF (the retired default)
    # stops services/trigger_engine.py's run() loop from firing anything out
    # of legacy storage/profiles/ data: no trigger_fired/pre_scheduled_fired
    # broadcasts (the doubling this retired — SPECTRA's bridge classified
    # every one of those into a flare, on top of his own SPECTRA triggers),
    # no preview, no pre-ramp, no scene-override prep. The TriggerEngine
    # object itself, and everything else it does OUTSIDE that loop
    # (load_profile, apply_save, reload_shape_offset, demote_play_best,
    # reconsider_genre_blend — what auto_offset_service and guest_source
    # actually call), is untouched: those subsystems hold a reference to
    # the engine singleton, not to this flag. Flip back to True — PATCH /api/settings or the checkbox on the
    # Settings page — to restore legacy firing; checked fresh every tick,
    # no restart needed.
    legacy_trigger_engine_enabled: bool = False

    # ── Trigger import policy ────────────────────────────────────────────────
    # What a RE-import of a song's analyzed triggers does to triggers that are
    # already in that song's profile. The two behaviours are switchable with
    # no code change — this is a genuinely open product trade, put to the
    # owner rather than baked in (see services/trigger_identity.py).
    #
    #   "protect" (default) — a trigger already in the profile is left exactly
    #       as it stands; only genuinely NEW analyzed marks are added. His
    #       hand edits (a moved mark, a retuned intensity, a disabled row)
    #       survive every re-import. Mirrors the show side's own rule, where a
    #       trigger authored on SPECTRA's card is never touched by a sync.
    #   "replace" — the analyzed result wins: an existing trigger at the same
    #       identity is overwritten with the freshly analyzed one, and marks
    #       the new analysis no longer produces drop out of the profile.
    #
    # Either way an import NEVER deletes from the fired store — automatic
    # writers sync upsert-only (services/spectra_trigger_sync_client.py).
    trigger_import_policy: str = "protect"     # "protect" | "replace"

    # ── Last.fm (genre fallback) ─────────────────────────────────────────────
    lastfm_api_key: str = ""
    lastfm_username: str = ""

    # ── Absorb Music (services/absorb.py) ─────────────────────────────────────
    # River's parec offset governor publishes {seq, dropped_total_ms} here.
    # A `seq` that moves during a capture means the governor dropped audio —
    # a silent elision the gap check can never see — so Absorb re-queues the
    # song. Unreadable / absent = unknown, which never condemns anything.
    # His settings (the playlist, the bar, the schedule) are NOT here: they
    # live in storage/absorb.json (models/absorb.py's AbsorbConfig).
    absorb_governor_status_path: str = (
        "/home/javi/spotify-stack/spotify-config/parec-governor.json")

    # ── The capture lane (capture_lane/, the Jukebox plan's phase 4) ──────────
    # The hidden player "Serenity Capture" (account B, its own container in
    # /home/javi/spotify-stack) writes its PCM into its OWN FIFO, which
    # snapserver never reads, so nothing it plays is audible. The lane
    # (`python -m capture_lane`, its own process, loopback only) reads that
    # FIFO and turns one song at a time into the same shape files a normal
    # capture makes. See capture_lane/__init__.py.
    capture_lane_port: int = 8030
    # The hidden player's Spotify Connect name, matched EXACTLY (case aside).
    # Spotify's desktop client names itself after its container's hostname,
    # so account B sees it as "serenity-capture" (the container's DEVICE_NAME
    # is never used); "Serenity Capture" is only its name in prose. Account B
    # also sees "Serenity Guest" — snapserver's librespot, the house speakers
    # — so this must stay one exact name, never a looser match.
    capture_lane_device_name: str = "serenity-capture"
    capture_lane_fifo: str = "/home/javi/spotify-stack/capture-audio/capturefifo"
    capture_lane_governor_path: str = (
        "/home/javi/spotify-stack/capture-config/parec-governor.json")
    # Delay from Spotify's player to the governor's own input (PulseAudio's
    # record buffer), which the governor does not measure. 0 until a live
    # comparison against a normal capture of the same song says otherwise.
    capture_lane_extra_latency_ms: int = 0

    # ── Absorb Music: the silence (services/absorb_silence.py, phase 2) ──────
    # How the house volume (input_number.snap_volume, via River's
    # script.music_volume_set) is reached. "spectra" (the default) goes
    # through SPECTRA's narrow /spectra/api/house-audio route, which holds the
    # working Home Assistant token and the ONE ramp owner
    # (spectra/services/ha_volume_ease.py). "direct" calls Home Assistant
    # with HOME_ASSISTANT_HOST / HOME_ASSISTANT_TOKEN below — verified
    # 2026-10-20 to be the .env.template placeholder (HA answers 401), so it
    # is not the default. See api/ha_client.py.
    absorb_ha_via: str = "spectra"
    home_assistant_host: str = ""
    home_assistant_token: str = ""    # never logged
    # The Snapcast client that FEEDS THE CAPTURE (a null sink — no room
    # hears it). Never silenced; the proof asserts it is untouched.
    absorb_capture_client_name: str = "Effects Host"
    # The stream absorb's music rides, and the announcement stream: a room
    # on the TTS stream is hearing an announcement, not absorb, and is left
    # alone (River's announcements may be urgent — report §6.2).
    absorb_music_stream_id: str = "Spotify"
    absorb_tts_stream_id: str = "TTS"
    # River's unconditional per-window audio block (pretake-endpoint.py's
    # AUDIO_HARD_BLOCK). Present = Absorb refuses (and stops), unless an
    # "allow=" line in it names "absorb" — her own label rule, verbatim.
    absorb_audio_hard_block_path: str = (
        "/home/javi/fleet-homelab/state/.audio-hard-block")
    # Spotify poll interval while a window holds the house silent, so his
    # own music taking over is seen within about a second, not five
    # (report §6.1 — the yield is the one thing that must be fast).
    absorb_poll_interval_ms: int = 1000


settings = Settings()
