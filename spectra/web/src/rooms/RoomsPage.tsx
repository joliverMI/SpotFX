/** ROOM BUILDER (/rooms) — name a room, pick its CARRIERS (the things he
 * runs effects on), calibrate its axis with two taps on the live camera,
 * and run a mapping sync.
 *
 * A CARRIER, not a fixture: his tv-mapper reaches a backlight and both
 * sconces, so a fixture-keyed picker could not name what he calibrates.
 * spectra/services/carriers.py is the criterion, and the /devices page —
 * which answers a different question, "does this back something driven" —
 * is untouched by it.
 *
 * FUNCTION FIRST, his standing order. There is no room visualisation here
 * and deliberately no placement sketch: the map is MEASURED, and a drawing
 * of where he thinks a fixture is would be the first step toward solving
 * for fixture coordinates, which this whole design exists not to do. Each
 * emitter's state is shown as what it actually is — a small heat thumbnail
 * of its measured footprint, or the words "not mapped".
 *
 * WHAT PRESSING "Map this room" DOES TO HIS ROOM, said on the page and not
 * only in the help: the whole room goes dark, one fixture at a time comes
 * up full white for about two seconds, and the show comes back between
 * every emitter. It runs on the same held-room machinery every preview in
 * this app uses, so a dropped phone or a closed tab hands the room back on
 * its own.
 *
 * THE CAMERA STAYS ON THIS DEVICE. The page reduces each frame to a 320x180
 * greyscale image and sends only those bytes; nothing else leaves the
 * phone, and the server stores only the derived map (numbers).
 *
 * THIS BROWSER IS A VIEWFINDER AND A REMOTE CONTROL, NOT AN INSTRUMENT
 * (2026-09-02). The preview, Start camera and the two axis taps are exactly
 * as first-class as they ever were — aiming is a live picture and a
 * person's judgement, and neither cares whether the sensor obeys its own
 * exposure control. The RUN BUTTONS stay here too, and they now execute
 * against whatever the NATIVE capture client has established: he presses it
 * here, that machine measures it. What a browser session may no longer do
 * is BE the camera a calibration-grade run measures with — see
 * spectra/services/capture_source.py for the evening that settled it.
 *
 * SO THE BUTTON IS NEVER DEAD FOR THAT REASON. It is enabled whenever SOME
 * camera is holding the room, and a press with only a browser session
 * present comes back with the server's own sentence naming the one next
 * step. A disabled button explains nothing; the refusal explains everything,
 * and it is the same wording the gate itself uses. */
import { Link } from 'react-router-dom';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import HelpLink from '../help/HelpLink';
import { apiDel, apiGet, apiPost } from '../api/client';
import { useToast } from '../components/Toast';
import HeatThumbnail from './HeatThumbnail';
import { NeedsTodaysSystem } from '../components/TwoSystems';
import UnattendedCard from './UnattendedCard';
import { MappingCapture, MappingClient, type LockState, secureContextProblem } from './mappingCapture';

type PixelRange = { virtual_id: string; start: number; end: number };
type Footprint = {
  emitter_id: string;
  label: string;
  carrier_id: string;
  whole_carrier: boolean;
  ranges: PixelRange[];
  virtual_ids: string[];
  mapped: boolean;
  /** Ran, and this pose's camera saw none of its light. Not an error. */
  unseen: boolean;
  note: string;
  weight: number;
  /** Whisper signal against the strongest footprint in the SAME room. A
   * thumbnail is normalised to its own peak, so it cannot show this. */
  faint?: boolean;
  weight_share?: number;
  axis_profile: number[];
  thumbnail: number[][];
  capture: Record<string, unknown>;
};
/** The session's standing, from `capture_runs.session_view()`. Three answers
 * that can disagree and must not be collapsed: `refusal` is why the CAMERA
 * is not trusted yet (the exposure lock), `calibration_refusal` is why this
 * CLIENT may not measure at all (the browser's demotion — not a fault in the
 * session), and `measured_by` names whose camera a run would use. */
type CaptureSource = {
  present: boolean;
  locked: boolean;
  source: 'native' | 'browser' | 'none';
  calibration_grade: boolean;
  calibration_refusal: string;
  measured_by: string;
  aiming: boolean;
  pose_id: string;
  client: Record<string, unknown>;
};
type Room = {
  id: string;
  name: string;
  carrier_ids: string[];
  /** Members that are SITTING OUT: still in the room, skipped by runs and
   * not offered to room effects. `selected_carrier_ids` is the server's own
   * resolution of the two, so the page never re-derives it. */
  deselected_carrier_ids: string[];
  selected_carrier_ids: string[];
  axis: { kind: string; floor: { x: number; y: number } | null; ceiling: { x: number; y: number } | null };
  granularity: string;
  block_pixels: number;
  footprints: Footprint[];
  mapped_ids: string[];
  mapped_carriers: string[];
  unmapped_ids: string[];
  unseen_ids?: string[];
  faint_ids?: string[];
  peak_weight?: number;
};
type PlanEmitter = {
  emitter_id: string; carrier_id: string; label: string;
  virtual_ids: string[]; ranges: PixelRange[]; whole_carrier: boolean; note: string;
};
/** THE EXPOSURE COMPARISON'S answer. `better` is computed from the two
 * weights, never chosen; `summary` is the sentence, including what the
 * comparison does NOT license. */
type ExposureRun = {
  ok: boolean;
  reason?: string;
  emitter_label?: string;
  better?: string;
  ratio?: number | null;
  summary?: string;
  seconds?: number;
  regimes?: { label: string; ok: boolean; weight: number; unseen?: boolean;
              reason?: string; capture_s?: number; observed_fps?: number }[];
  notes?: string[];
  problems?: string[];
};

type RunPlan = {
  granularity: string; block_pixels: number; count: number;
  estimated_seconds: number; truncated: boolean; problems: string[];
  /** How long ONE continuous hold is allowed for this run. The capture is a
   * single dark room from the first emitter to the last since
   * fm/mapping-one-dark-hold, so the bound belongs beside the count — it is
   * part of what he agrees to by pressing. `too_long` is the sentence when
   * the run is past the hard cap on one hold: the run REFUSES, it is never
   * truncated, and nothing here ever changes his granularity to make it
   * fit. */
  hold_ceiling_seconds?: number; too_long?: string;
  warnings?: string[]; notes?: string[];
  per_carrier: Record<string, string>; emitters: PlanEmitter[];
  brightness?: { device_id: string; state: string; value: number | null; percent: number | null; low: boolean; reason: string }[];
  sub_device: boolean; spectra_owns: boolean;
};
type CarrierRow = { id: string; devices: string[]; device_names: string[]; device_types: string[] };
type HiddenRow = { id: string; all_devices: string[]; reason: string };
type EmitterResult = {
  emitter_id: string; mapped: boolean; unseen?: boolean; reason: string; weight: number;
  dark_frames: number; lit_frames: number; saturated_fraction: number; seconds: number;
  carrier_id: string; label: string; ranges: PixelRange[];
};
type RunResult = {
  ok: boolean; reason: string; seconds: number; emitters: EmitterResult[];
  mapped_count?: number; unseen_count?: number; summary?: string;
  granularity: string; block_pixels: number;
  per_carrier: Record<string, string>; problems: string[]; room?: Room;
  refusal?: string; partial?: boolean; warnings?: string[]; notes?: string[];
};

const EMPTY_AXIS = { kind: 'vertical', floor: null, ceiling: null };

/** What one capture run treats as an emitter. His own correction: a strip
 * wrapped round a television has to be mappable in PARTS, or a wave can
 * only ever dim the whole television at once. "Auto" is the shipped
 * default and resolves PER CARRIER — segments for a strip, the whole
 * carrier for a Hue bulb — so this is a choice for THIS run, never a
 * setting the system carries around. */
const GRANULARITIES: { value: string; label: string; hint: string }[] = [
  { value: 'auto', label: 'Auto', hint: 'segments for a strip, the whole fixture for a bulb' },
  { value: 'whole', label: 'Whole carrier', hint: 'one measurement each — the fastest run' },
  { value: 'segment', label: 'Segments', hint: 'one per configured run of the strip' },
  { value: 'block', label: 'Blocks', hint: 'cut every strip into equal pixel blocks' },
];

export default function RoomsPage() {
  const toast = useToast();
  const [rooms, setRooms] = useState<Room[]>([]);
  const [carriers, setCarriers] = useState<CarrierRow[]>([]);
  const [hidden, setHidden] = useState<HiddenRow[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [draftName, setDraftName] = useState('');
  const [busy, setBusy] = useState(false);
  const [run, setRun] = useState<RunResult | null>(null);
  const [plan, setPlan] = useState<RunPlan | null>(null);
  // THE TWO LEVERS, as a per-run choice with the shipped behaviour as the
  // default: an empty box asks for nothing, which is converge-then-freeze
  // exactly as it always was. 2000 is a fifth of a second in the 100-us
  // units both the browser and V4L2 already speak.
  const [exposureTime, setExposureTime] = useState<string>('2000');
  const [gain, setGain] = useState<string>('');
  const [expRun, setExpRun] = useState<ExposureRun | null>(null);
  const [expBusy, setExpBusy] = useState(false);

  // capture
  /** WHO IS HOLDING THE CAMERA AND WHAT THEY MAY DO — read from
   * `/rooms/map/status`, which gets it from the SAME function the run gate
   * calls, so this line can never promise something a press would refuse.
   * `calibration_refusal` is empty exactly when a run may go. */
  const [source, setSource] = useState<CaptureSource | null>(null);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const captureRef = useRef<MappingCapture | null>(null);
  const clientRef = useRef<MappingClient | null>(null);
  const [lock, setLock] = useState<LockState | null>(null);
  const [refusal, setRefusal] = useState<string | null>(null);
  /** A REFUSAL SENTENCE from the mapping route, shown where the run's own
   * result lands rather than as a toast: "the lights are released, take the
   * room back" is an instruction, and an instruction that scrolls away in
   * three seconds is not one. */
  const [mapRefusal, setMapRefusal] = useState<string | null>(null);
  const [cameraOn, setCameraOn] = useState(false);
  const [frames, setFrames] = useState(0);
  const [tapping, setTapping] = useState<'floor' | 'ceiling' | null>(null);

  const room = useMemo(() => rooms.find((r) => r.id === selected) ?? null, [rooms, selected]);
  const insecure = secureContextProblem();

  const loadRooms = useCallback(async () => {
    const body = await apiGet<{ rooms: Room[] }>('/rooms');
    setRooms(body.rooms);
    setSelected((cur) => cur ?? body.rooms[0]?.id ?? null);
  }, []);

  useEffect(() => {
    void loadRooms();
    void apiGet<{ carriers: CarrierRow[]; hidden: HiddenRow[] }>('/rooms/carriers')
      .then((b) => { setCarriers(b.carriers); setHidden(b.hidden ?? []); })
      .catch(() => { setCarriers([]); setHidden([]); });
  }, [loadRooms]);

  useEffect(() => () => {
    captureRef.current?.stop();
    clientRef.current?.close();
  }, []);

  /** WHOSE CAMERA, polled. A capture client can arrive or go away without
   * this page doing anything, and the answer decides both what the status
   * line says and whether pressing a run is worth offering — so it is read
   * on a slow timer rather than only at mount. Three seconds: a client
   * connects in one and nothing here is time-critical. */
  useEffect(() => {
    let live = true;
    const read = async () => {
      try {
        const body = await apiGet<{ capture_source: CaptureSource }>('/rooms/map/status');
        if (live) setSource(body.capture_source ?? null);
      } catch {
        if (live) setSource(null);
      }
    };
    void read();
    const t = window.setInterval(() => void read(), 3000);
    return () => { live = false; window.clearInterval(t); };
  }, []);

  const startCamera = useCallback(async () => {
    if (cameraOn) return;
    try {
      const client = new MappingClient();
      await client.connect();
      clientRef.current = client;
      client.onMessage((m) => {
        if (typeof m.refusal === 'string' || m.refusal === null) setRefusal((m.refusal as string) ?? null);
      });
      const capture = new MappingCapture(videoRef.current!, {
        onFrame: (f) => {
          setFrames((n) => n + 1);
          client.send({
            type: 'frame', mime: 'image/grey8', width: f.width, height: f.height,
            // WHAT THE CANVAS WAS DRAWN FROM, so the server can drop any
            // frame bigger than its own camera image rather than counting
            // interpolated pixels as resolution (see mappingCapture.ts).
            source_width: f.sourceWidth, source_height: f.sourceHeight,
            captured_at_ms: f.capturedAtMs, data: f.b64, lock: capture.lock,
          });
        },
        onLock: (l) => setLock(l),
        onError: (msg) => toast(msg, 'error'),
      });
      captureRef.current = capture;
      // A RUN ASKS THE CAMERA FOR ITS FRAME SIZE AND LEVERS. The
      // commissioning read needs 1920x1080 to tell individual LEDs apart;
      // a map stays at 320x180. The page answers the `config` message and
      // reports what the camera actually did — it never decides to proceed
      // anyway, which stays the server's call.
      client.onMessage((m) => {
        if (m.type !== 'config') return;
        void capture
          .applyConfig({
            frame_size: (m.frame_size as { width: number; height: number } | null) ?? null,
            exposure_time: (m.exposure_time as number | null) ?? null,
            gain: (m.gain as number | null) ?? null,
          })
          .then((l) => {
            setLock(l);
            client.send({ type: 'lock', ...l });
          });
      });
      await capture.start(5);
      client.send({
        type: 'hello', user_agent: navigator.userAgent,
        secure_context: window.isSecureContext, lock: capture.lock,
      });
      setLock(capture.lock);
      setCameraOn(true);
    } catch (err) {
      toast(String(err), 'error');
    }
  }, [cameraOn, toast]);

  const stopCamera = useCallback(() => {
    captureRef.current?.stop();
    clientRef.current?.close();
    captureRef.current = null;
    clientRef.current = null;
    setCameraOn(false);
    setLock(null);
    setRefusal(null);
  }, []);

  /** Every save is SERIALIZED through one chain and reads the room state
   * that exists when its turn comes, not the render closure that queued it.
   * Two quick taps on two device chips used to lose the first: both handlers
   * closed over the same pre-save `room`, and the second POST overwrote the
   * first with a device list that never had it. Found by walking this page
   * in a real browser, not by reading it.
   *
   * The two per-carrier endpoints below (remove / deselect) join this SAME
   * chain — not a chain of their own — because `saveRoom`'s POST sends the
   * WHOLE `carrier_ids` list from whatever `roomsRef.current` held at its
   * turn. A remove/deselect call that ran outside the chain could still
   * land between a save's read and its write, so a stale rename or chip
   * toggle would resurrect a carrier `removeCarrier` had just dropped. */
  const roomsRef = useRef<Room[]>([]);
  roomsRef.current = rooms;
  const saveChain = useRef<Promise<unknown>>(Promise.resolve());

  const enqueue = useCallback(<T,>(run: () => Promise<T>): Promise<T> => {
    const next = saveChain.current.then(run);
    saveChain.current = next.catch(() => undefined);
    return next;
  }, []);

  const saveRoom = useCallback((
    build: (current: Room | null) => (Partial<Room> & { name: string }) | null,
    roomId?: string | null,
  ): Promise<Room | null> => enqueue(async () => {
    const current = roomId ? roomsRef.current.find((r) => r.id === roomId) ?? null : null;
    const patch = build(current);
    if (!patch) return null;
    setBusy(true);
    try {
      const saved = await apiPost<Room>('/rooms', {
        id: patch.id ?? roomId ?? null, name: patch.name,
        carrier_ids: patch.carrier_ids ?? [], axis: patch.axis ?? EMPTY_AXIS,
        granularity: patch.granularity ?? null,
        block_pixels: patch.block_pixels ?? null,
        deselected_carrier_ids: patch.deselected_carrier_ids ?? null,
      });
      const body = await apiGet<{ rooms: Room[] }>('/rooms');
      roomsRef.current = body.rooms;
      setRooms(body.rooms);
      setSelected(saved.id);
      return saved;
    } catch (err) {
      toast(String(err), 'error');
      return null;
    } finally {
      setBusy(false);
    }
  }), [enqueue, toast]);

  const toggleCarrier = useCallback((carrierId: string) => {
    const id = selected;
    if (!id) return;
    void saveRoom((current) => {
      if (!current) return null;
      const next = current.carrier_ids.includes(carrierId)
        ? current.carrier_ids.filter((c) => c !== carrierId)
        : [...current.carrier_ids, carrierId];
      return { ...current, carrier_ids: next };
    }, id);
  }, [selected, saveRoom]);

  /** THE TWO PER-MEMBER CONTROLS, and why they are not one button.
   *
   * "Remove from room" edits MEMBERSHIP: the carrier leaves this room and
   * its footprints go with it. It is never a device delete — the carrier,
   * its settings and its place in every other room are untouched, and the
   * Devices page has no delete at all. It is reversible from the picker
   * above, so it asks nothing before doing it.
   *
   * "Deselect" edits PARTICIPATION: the carrier stays in the room with
   * everything it has measured, and simply sits out — skipped by mapping
   * runs, not offered to room effects. Re-selecting restores it with
   * nothing to re-measure.
   *
   * They are deliberately not adjacent lookalikes: the remove button is
   * labelled in full and separated from the toggle. */
  const refreshRooms = useCallback(async (): Promise<Room[]> => {
    const body = await apiGet<{ rooms: Room[] }>('/rooms');
    roomsRef.current = body.rooms;
    setRooms(body.rooms);
    return body.rooms;
  }, []);

  const removeCarrier = useCallback((carrierId: string) => {
    const id = selected;
    if (!id) return;
    void enqueue(async () => {
      setBusy(true);
      try {
        await apiDel(`/rooms/${id}/carriers/${encodeURIComponent(carrierId)}`);
        await refreshRooms();
        toast(`${carrierId} removed from this room`, 'success');
      } catch (err) {
        toast(String(err), 'error');
      } finally {
        setBusy(false);
      }
    });
  }, [selected, enqueue, refreshRooms, toast]);

  const setCarrierSelected = useCallback((carrierId: string, next: boolean) => {
    const id = selected;
    if (!id) return;
    void enqueue(async () => {
      setBusy(true);
      try {
        await apiPost(`/rooms/${id}/carriers/${encodeURIComponent(carrierId)}/selected`,
          { selected: next });
        await refreshRooms();
      } catch (err) {
        toast(String(err), 'error');
      } finally {
        setBusy(false);
      }
    });
  }, [selected, enqueue, refreshRooms, toast]);

  /** The axis calibration: two taps on the live preview. Stored in
   * NORMALIZED frame coordinates, which is all the map ever wants — a
   * direction in the picture, never a height in metres. */
  const onPreviewTap = useCallback((e: React.MouseEvent<HTMLDivElement>) => {
    const which = tapping;
    const id = selected;
    if (!which || !id) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const point = {
      x: Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width)),
      y: Math.max(0, Math.min(1, (e.clientY - rect.top) / rect.height)),
    };
    setTapping(which === 'floor' ? 'ceiling' : null);
    void saveRoom((current) => (current
      ? { ...current, axis: { ...current.axis, kind: current.axis.kind || 'vertical', [which]: point } }
      : null), id);
  }, [tapping, selected, saveRoom]);

  const granularity = room?.granularity ?? 'auto';
  const blockPixels = room?.block_pixels ?? 30;

  /** The plan is a READ: it says how many emitters the current granularity
   * produces and how long the room will be dark, before he presses. A
   * nineteen-emitter run is a different act from a two-emitter one and he
   * should not learn that from a progress bar. */
  const refreshPlan = useCallback(async (id: string, g: string, block: number) => {
    try {
      setPlan(await apiGet<RunPlan>(
        `/rooms/${id}/plan?granularity=${encodeURIComponent(g)}&block_pixels=${block}`));
    } catch {
      setPlan(null);
    }
  }, []);

  useEffect(() => {
    if (!room) { setPlan(null); return; }
    void refreshPlan(room.id, granularity, blockPixels);
    // Deselecting a member changes what the run WOULD light, so the plan
    // (emitter count and dark seconds) has to be re-read for it too.
  }, [room?.id, room?.carrier_ids.join(','),
      room?.deselected_carrier_ids?.join(','), granularity, blockPixels,
      refreshPlan]);

  const setGranularity = useCallback((value: string) => {
    const id = selected;
    if (!id) return;
    void saveRoom((current) => (current ? { ...current, granularity: value } : null), id);
  }, [selected, saveRoom]);

  const setBlockPixels = useCallback((value: number) => {
    const id = selected;
    if (!id || !Number.isFinite(value)) return;
    void saveRoom((current) => (
      current ? { ...current, block_pixels: Math.max(1, Math.round(value)) } : null), id);
  }, [selected, saveRoom]);

  const mapRoom = useCallback(async () => {
    if (!room) return;
    setBusy(true);
    setRun(null);
    setMapRefusal(null);
    try {
      const result = await apiPost<RunResult>(`/rooms/${room.id}/map`, {
        granularity, block_pixels: blockPixels,
      });
      setRun(result);
      if (result.reason && !result.ok) setMapRefusal(result.reason);
      if (result.room) setRooms((rs) => rs.map((r) => (r.id === result.room!.id ? result.room! : r)));
      const mapped = result.emitters.filter((e) => e.mapped).length;
      if (result.ok) toast(`${result.summary ?? `${mapped} mapped`} · ${result.seconds}s`, 'success');
      else if (result.partial) toast(`Stopped after ${mapped} emitter(s) — the reason is on the page`, 'error');
      else toast('Mapping was refused — the reason is on the page', 'error');
    } catch (err) {
      // A named refusal arrives as `detail` on a 409 and client.ts folds it
      // into the Error message; show the sentence itself, never the code.
      const text = String(err);
      const named = text.includes(': ') ? text.slice(text.indexOf(': ') + 2) : text;
      setMapRefusal(named);
      toast('Mapping was refused — the reason is on the page', 'error');
    } finally {
      setBusy(false);
    }
  }, [room, granularity, blockPixels, toast]);

  const runExposureTest = useCallback(async () => {
    if (!room) return;
    setExpBusy(true);
    setExpRun(null);
    const body = {
      exposure_time: exposureTime.trim() ? Number(exposureTime) : null,
      gain: gain.trim() ? Number(gain) : null,
    };
    try {
      setExpRun(await apiPost<ExposureRun>(`/rooms/${room.id}/exposure-test`, body));
    } catch (err) {
      const text = String(err);
      setExpRun({
        ok: false,
        reason: text.includes(': ') ? text.slice(text.indexOf(': ') + 2) : text,
      });
    } finally {
      setExpBusy(false);
    }
  }, [room, exposureTime, gain]);

  const axisReady = !!(room?.axis.floor && room?.axis.ceiling);

  return (
    <div className="rooms-page">
      <h2>
        Rooms <HelpLink topic="room-builder" />
      </h2>
      <p className="muted rooms-lede">
        A room is the set of things you run effects on, and a MEASURED map of where each
        one&apos;s light lands. Mapping takes the room dark, lights one at a time for about
        two seconds, and photographs the result — the show comes back between every one.
      </p>
      <NeedsTodaysSystem
        what="Mapping a room"
        why="a map lights each light alone through Disco Lights' own engine, which drives the lights only on today's system."
      />

      <div className="rooms-layout">
        {/* ── rooms list ── */}
        <section className="rooms-list card">
          <h3>Rooms</h3>
          {rooms.map((r) => (
            <button
              key={r.id}
              className={`room-row ${r.id === selected ? 'active' : ''}`}
              onClick={() => { setSelected(r.id); setRun(null); }}
            >
              <span className="room-row-name">{r.name}</span>
              <span className="muted">
                {/* DEVICES, not emitters: a strip mapped per segment carries
                  * several emitter ids, and "3/1 mapped" would read as a bug. */}
                {(r.mapped_carriers ?? r.mapped_ids).length}/{r.carrier_ids.length} mapped
                {(r.deselected_carrier_ids?.length ?? 0) > 0
                  && ` · ${r.deselected_carrier_ids.length} sitting out`}
                {r.mapped_ids.length > (r.mapped_carriers ?? r.mapped_ids).length
                  ? ` · ${r.mapped_ids.length} emitters` : ''}
              </span>
            </button>
          ))}
          <div className="room-new">
            <input
              value={draftName}
              placeholder="New room name…"
              onChange={(e) => setDraftName(e.target.value)}
            />
            <button
              disabled={!draftName.trim() || busy}
              onClick={async () => {
                const saved = await saveRoom(() => ({
                  name: draftName.trim(), carrier_ids: [], axis: EMPTY_AXIS }));
                if (saved) setDraftName('');
              }}
            >
              + Create
            </button>
          </div>
        </section>

        {/* ── the selected room ── */}
        <section className="room-detail card">
          {!room && <p className="muted">Create a room to begin.</p>}
          {room && (
            <>
              <div className="room-detail-head">
                <input
                  className="room-name-input"
                  value={room.name}
                  onChange={(e) => setRooms((rs) => rs.map((r) => (r.id === room.id ? { ...r, name: e.target.value } : r)))}
                  onBlur={() => void saveRoom((c) => (c ? { ...c, name: room.name } : null), room.id)}
                />
                <button
                  className="danger"
                  onClick={async () => {
                    await apiDel(`/rooms/${room.id}`);
                    setSelected(null);
                    await loadRooms();
                  }}
                >
                  Delete room
                </button>
              </div>

              <h4>
                What you run effects on <HelpLink topic="room-builder-devices" />
              </h4>
              <p className="muted small">
                These are the things you address in Disco Lights — one of them can span several
                fixtures (the TV mapper reaches the backlight and both sconces), and that is
                what gets calibrated. Their spill onto the ceiling and floor is captured in
                their footprints, so those need nothing of their own.
              </p>
              <div className="device-chips">
                {carriers.map((c) => (
                  <button
                    key={c.id}
                    className={`chip ${room.carrier_ids.includes(c.id) ? 'on' : ''}`}
                    onClick={() => void toggleCarrier(c.id)}
                    title={c.device_names.length
                      ? `lights: ${c.device_names.join(', ')}`
                      : 'no fixture'}
                  >
                    {c.id}
                  </button>
                ))}
                {!carriers.length && <span className="muted">nothing to map</span>}
              </div>
              {hidden.length > 0 && (
                <p className="muted small">
                  Not listed: {hidden.map((h) => h.id).join(', ')} — nothing in its chain emits
                  light, so a camera has nothing to photograph. The Devices page still lists it.
                </p>
              )}

              <h4>
                Emitters <HelpLink topic="room-builder-what" />
              </h4>
              <p className="muted small">
                Each carrier can sit out of runs and effects while staying in the room, or be
                removed from the room entirely — two different things.{' '}
                <HelpLink topic="room-members" />{' '}
                <Link to="/devices?tab=live&view=room">Watch them live on the room map →</Link>
              </p>
              {/* One card per EMITTER, grouped under the carrier it belongs to.
                * A carrier mapped whole has one; a strip mapped per segment has
                * one for each pixel range, and the range is shown because it
                * is the addressing fact that distinguishes them — never a
                * position in the room. */}
              {room.carrier_ids.map((carrierId) => {
                const fps = room.footprints.filter(
                  (f) => (f.carrier_id || f.emitter_id) === carrierId);
                const sitting = (room.deselected_carrier_ids ?? []).includes(carrierId);
                const names = carriers.find((c) => c.id === carrierId)?.device_names ?? [];
                return (
                  <div key={carrierId} className={`emitter-device${sitting ? ' sitting-out' : ''}`}>
                    {/* The member row. Two DIFFERENT controls, and they read
                      * as different at the moment of pressing: a toggle that
                      * sits the carrier out of runs, and a spelled-out
                      * "Remove from room" that edits this room's membership
                      * and nothing else. Never a bare "Delete" next to a
                      * carrier — there is no device delete in this app. */}
                    <div className="emitter-device-row">
                      <span className="emitter-device-name">
                        {carrierId}
                        {fps.length > 1 && (
                          <span className="muted small"> — {fps.length} emitters</span>
                        )}
                        {names.length > 0 && (
                          <span className="muted small"> · lights: {names.join(', ')}</span>
                        )}
                        {sitting && (
                          <span className="warn small"> · sitting out</span>
                        )}
                      </span>
                      <span className="emitter-device-actions">
                        <button
                          className={`chip ${sitting ? '' : 'on'}`}
                          disabled={busy}
                          onClick={() => setCarrierSelected(carrierId, sitting)}
                          title={sitting
                            ? 'Sitting out: skipped by mapping runs and not offered to room effects. Press to take part again.'
                            : 'Taking part in mapping runs and room effects. Press to sit this carrier out, keeping it in the room.'}
                        >
                          {sitting ? 'Deselected' : 'Selected'}
                        </button>
                        <button
                          className="link-button danger"
                          disabled={busy}
                          onClick={() => removeCarrier(carrierId)}
                          title="Take this carrier out of THIS room. It is not deleted; add it back from the picker above."
                        >
                          Remove from room
                        </button>
                      </span>
                    </div>
                    <div className="emitter-grid">
                      {(fps.length ? fps : [null]).map((fp, i) => {
                        const range = fp?.ranges?.[0];
                        return (
                          <div key={fp?.emitter_id ?? `${carrierId}-${i}`} className="emitter-card">
                            <HeatThumbnail
                              grid={fp?.thumbnail ?? []}
                              title={fp?.unseen ? 'no light seen from this pose'
                                : fp ? `weight ${fp.weight.toFixed(2)}${fp.faint ? ' — faint' : ''}`
                                : 'not mapped'}
                            />
                            <div className="emitter-meta">
                              <strong>
                                {range ? `px ${range.start}–${range.end}` : carrierId}
                              </strong>
                              {fp?.unseen ? (
                                /* RAN, and this pose saw nothing of it. A
                                 * fact, not a warning: a second pose can
                                 * see it later. */
                                <span className="muted small" title={fp.note}>
                                  no light seen from this pose
                                </span>
                              ) : fp?.mapped ? (
                                <>
                                  {/* The thumbnail above is normalised to its
                                    * OWN peak, so it looks equally convincing
                                    * however little light it holds. The weight
                                    * is the magnitude it normalised away, and
                                    * it is never shown without it. */}
                                  <span className="muted small">
                                    weight {fp.weight < 10 ? fp.weight.toFixed(2) : fp.weight.toFixed(1)}
                                    {typeof fp.weight_share === 'number' && room.peak_weight
                                      ? ` · ${Math.round(fp.weight_share * 100)}% of this room's brightest`
                                      : ''}
                                  </span>
                                  {fp.faint && (
                                    <span className="warn small">
                                      ⚠ faint — this shape is mostly noise magnified by the
                                      thumbnail. Check the fixture is not turned down, and map again.
                                    </span>
                                  )}
                                  {Number(fp.capture.saturated_fraction) > 0.02 && (
                                    <span className="warn small">
                                      ⚠ {(Number(fp.capture.saturated_fraction) * 100).toFixed(0)}% of frames clipped —
                                      shape is fine, weight understates this fixture
                                    </span>
                                  )}
                                </>
                              ) : (
                                <span className="muted small">not mapped</span>
                              )}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                );
              })}
              <div className="emitter-grid">
                {!room.carrier_ids.length && <span className="muted">pick something first</span>}
              </div>
            </>
          )}
        </section>

        {/* ── the camera ── */}
        <section className="room-capture card">
          <h3>
            Capture <HelpLink topic="room-mapping-run" />
          </h3>
          {insecure && <p className="warn">{insecure}</p>}
          <div className="capture-preview" onClick={onPreviewTap}>
            {/* eslint-disable-next-line jsx-a11y/media-has-caption */}
            <video ref={videoRef} playsInline muted />
            {room?.axis.floor && (
              <div className="axis-mark floor" style={{ left: `${room.axis.floor.x * 100}%`, top: `${room.axis.floor.y * 100}%` }}>
                floor
              </div>
            )}
            {room?.axis.ceiling && (
              <div className="axis-mark ceiling" style={{ left: `${room.axis.ceiling.x * 100}%`, top: `${room.axis.ceiling.y * 100}%` }}>
                ceiling
              </div>
            )}
            {tapping && <div className="tap-hint">tap the {tapping}</div>}
          </div>

          <div className="capture-controls">
            {!cameraOn ? (
              <button onClick={() => void startCamera()} disabled={!!insecure}>Start camera</button>
            ) : (
              <button onClick={stopCamera}>Stop camera</button>
            )}
            <button
              disabled={!room || !cameraOn}
              onClick={() => setTapping('floor')}
            >
              {axisReady ? 'Re-calibrate axis' : 'Calibrate axis (2 taps)'}
            </button>
            <HelpLink topic="room-mapping-axis" title="How the axis is calibrated" />
          </div>

          <dl className="capture-status">
            <dt>
              Camera <HelpLink topic="room-mapping-privacy" title="Where the camera goes" />
            </dt>
            <dd>{cameraOn ? `${frames} frames sent` : 'off'}</dd>
            <dt>
              Exposure <HelpLink topic="camera-settings" title="Frame size and the manual levers" />
            </dt>
            <dd className={lock?.exposure_locked ? 'ok' : 'warn'}>
              {lock ? (lock.exposure_locked ? 'locked' : `${lock.exposure_mode || 'unknown'} — NOT locked`) : '—'}
            </dd>
            <dt>White balance</dt>
            <dd className={lock?.white_balance_locked ? 'ok' : 'warn'}>
              {lock ? (lock.white_balance_locked ? 'locked' : `${lock.white_balance_mode || 'unknown'} — NOT locked`) : '—'}
            </dd>
            <dt>Axis</dt>
            <dd className={axisReady ? 'ok' : 'warn'}>{axisReady ? 'calibrated' : 'not calibrated'}</dd>
          </dl>

          {refusal && <p className="warn refusal">{refusal}</p>}

          {/* WHOSE CAMERA A RUN WOULD USE. Two devices can be in this room
            * at once — a phone in his hand and a capture client on a shelf —
            * and a page offering a Start button owes an answer to "which one
            * is about to take the readings". Every sentence here is the
            * SERVER'S, from the same function the run gate calls. */}
          {source && (
            <p className={`capture-source ${
              source.calibration_grade ? 'ok' : source.present ? 'warn' : 'muted'} small`}>
              {source.measured_by}
              {source.pose_id && source.calibration_grade ? ` · pose ${source.pose_id}` : ''}
              {' '}<HelpLink topic="browser-is-a-viewfinder" />
            </p>
          )}
          {/* THE DEMOTION, said before he presses as well as after — but
            * never as a disabled button. He can still press it; this is so
            * he does not have to. */}
          {source?.present && !source.calibration_grade && (
            <p className="warn small">{source.calibration_refusal}</p>
          )}
          {/* ONE SESSION AT A TIME is how this protocol has always worked,
            * so starting the camera here takes it from the capture client —
            * which reconnects within a few seconds of Stop camera. Worth
            * saying plainly now that the two devices have different jobs. */}
          {cameraOn && source?.source === 'browser' && (
            <p className="muted small">
              While this camera is on, the page holds the session. Press Stop camera
              when you have finished aiming and the capture client takes it back
              within a few seconds.
            </p>
          )}

          <div className="map-granularity">
            <label>
              Map in
              <select
                value={granularity}
                disabled={!room || busy}
                onChange={(e) => setGranularity(e.target.value)}
              >
                {GRANULARITIES.map((g) => (
                  <option key={g.value} value={g.value}>{g.label}</option>
                ))}
              </select>
            </label>
            <HelpLink topic="room-mapping-granularity" title="What each granularity maps" />
            {granularity === 'block' && (
              <label>
                every
                <input
                  type="number" min={1} max={4096} step={1} value={blockPixels}
                  disabled={!room || busy}
                  onChange={(e) => setBlockPixels(Number(e.target.value))}
                />
                pixels
              </label>
            )}
            <span className="muted small">
              {GRANULARITIES.find((g) => g.value === granularity)?.hint}
            </span>
          </div>

          {/* THE PLAN READOUT, ABOVE the button and sized to be read by
            * someone already reaching for it. A CHECK BEFORE THE COST BEATS
            * A MESSAGE AFTER IT: pressing this takes his room dark for up to
            * a minute, and the two facts that decide which button he wants —
            * how many pieces, how long — cannot be small grey text he passes
            * on the way past. A one-piece map for a multi-pixel strip is not
            * a smaller number but a DIFFERENT OUTCOME (no wave can travel
            * along it), so the whole panel goes to the warning state, colour
            * and sentence together, rather than reporting "1" quietly. */}
          {plan ? (
            <div className={`plan-readout${plan.too_long || plan.warnings?.length ? ' warn-state' : ''}`}>
              <span className="plan-readout-count">
                {plan.count} piece{plan.count === 1 ? '' : 's'}
              </span>
              <span className="plan-readout-cost">
                dark for about {Math.round(plan.estimated_seconds)}s
                {plan.hold_ceiling_seconds
                  ? ` · held up to ${Math.round(plan.hold_ceiling_seconds / 60)} min`
                  : ''}
              </span>
              {plan.too_long ? (
                <span className="plan-readout-note warn">⛔ {plan.too_long}</span>
              ) : null}
              {plan.warnings?.length ? (
                plan.warnings.map((w) => (
                  <span key={w} className="plan-readout-note">⚠ {w}</span>
                ))
              ) : (
                <span className="plan-readout-note muted">
                  Hold the phone still: every footprint in a map is only comparable to the
                  others taken from the same position.
                </span>
              )}
              {plan.sub_device && !plan.spectra_owns && (
                <span className="plan-readout-note warn">
                  Disco Lights is not driving the lights, so this run would be refused.
                </span>
              )}
            </div>
          ) : (
            <p className="muted small">
              The room goes dark for about {Math.max(1, ((room?.selected_carrier_ids ?? room?.carrier_ids)?.length ?? 1) * 4)} seconds,
              and stays dark until the run finishes.
              Hold the phone still: every footprint in a map is only comparable to the others taken
              from the same position.
            </p>
          )}

          {/* ENABLED WHENEVER SOME CAMERA IS HOLDING THE ROOM — this
            * browser's, or a capture client's on another machine. It is
            * deliberately NOT disabled for a browser session: the server's
            * refusal names the reason and the one next step, and a greyed
            * button names neither. `refusal` (the exposure lock) still
            * disables only while THIS browser is the one holding it. */}
          <button
            className="primary"
            disabled={!room || busy || !(room.selected_carrier_ids ?? room.carrier_ids).length
                      || !!plan?.too_long
                      || !(source?.present || cameraOn)
                      || (!!refusal && source?.source !== 'native')}
            onClick={() => void mapRoom()}
          >
            {busy ? 'Mapping…' : 'Map this room'}
          </button>
          {/* NOTES say how the run will be carried out when it is not the
            * obvious way — mapping a copy-mapped carrier through the
            * fixture's own strip, for one. Plain text, not a warning: it is
            * not a problem, but it is not something to leave unsaid either. */}
          {plan?.notes?.length ? (
            <ul className="muted small">
              {plan.notes.map((n) => <li key={n}>{n}</li>)}
            </ul>
          ) : null}
          {plan?.problems?.length ? (
            <ul className="warn small">
              {plan.problems.map((p) => <li key={p}>{p}</li>)}
            </ul>
          ) : null}

          {mapRefusal && !run && (
            <div className="run-result">
              <strong>Refused</strong>
              <p className="warn">{mapRefusal}</p>
            </div>
          )}
          {run && (
            <div className="run-result">
              <strong>{run.ok ? 'Mapped' : run.partial ? 'Stopped part-way' : 'Refused'}</strong>
              {/* The complete account of the run: mapped AND unseen. "14
                * mapped" alone hides the 8 the camera could not see. */}
              {run.summary && <p className="muted small">{run.summary}</p>}
              {run.reason && !run.ok && <p className="warn">{run.reason}</p>}
              <ul>
                {run.emitters.map((e) => (
                  <li key={e.emitter_id} className={e.mapped ? 'ok' : e.unseen ? 'muted' : 'warn'}>
                    {e.label || e.emitter_id}: {e.mapped
                      ? `weight ${e.weight} · ${e.dark_frames}+${e.lit_frames} frames · ${e.seconds}s`
                      : e.reason}
                  </li>
                ))}
              </ul>
              {run.warnings?.length ? (
                <ul className="warn">
                  {run.warnings.map((w) => <li key={w}>{w}</li>)}
                </ul>
              ) : null}
              {run.notes?.length ? (
                <ul className="muted small">
                  {run.notes.map((n) => <li key={n}>{n}</li>)}
                </ul>
              ) : null}
              {run.problems?.length ? (
                <ul className="warn small">
                  {run.problems.map((p) => <li key={p}>{p}</li>)}
                </ul>
              ) : null}
            </div>
          )}
          {/* THE TWO-MINUTE QUESTION, next to the run whose answer it
            * explains: is a disappointing map the ROOM, or the camera's own
            * settings? One emitter, one pose, two regimes back to back.
            * It stores nothing, so it is safe to press as often as he
            * likes — which is exactly why it belongs here rather than
            * behind a warning. */}
          <div className="exposure-test">
            <h4>
              Exposure comparison <HelpLink topic="exposure-comparison" />
            </h4>
            <p className="muted small">
              Lights ONE piece twice — once at whatever the camera settled on, once at
              these settings — and says which measured more light. Stores nothing.
            </p>
            <div className="map-granularity">
              <label>
                Integration time
                <input
                  type="number" min={1} max={100000} step={100} value={exposureTime}
                  disabled={!room || expBusy || busy}
                  onChange={(e) => setExposureTime(e.target.value)}
                />
              </label>
              <span className="muted small">
                ×100µs{exposureTime.trim() ? ` — ${(Number(exposureTime) / 10000).toFixed(3)}s` : ''}
              </span>
              <label>
                Gain
                <input
                  type="number" min={0} max={100000} step={1} value={gain}
                  placeholder="—"
                  disabled={!room || expBusy || busy}
                  onChange={(e) => setGain(e.target.value)}
                />
              </label>
              <HelpLink topic="camera-settings" title="What these levers do, and what a long one costs" />
            </div>
            {/* Same rule as Map: enabled whenever SOME camera holds the
              * room, and the server's own sentence — never a grey button —
              * explains a browser session. A browser cannot reach gain at
              * all, which is half of what this compares, so the refusal is
              * the more useful answer here than anywhere. */}
            <button
              disabled={!room || busy || expBusy
                        || !(source?.present || cameraOn)
                        || (!!refusal && source?.source !== 'native')
                        || (!exposureTime.trim() && !gain.trim())}
              onClick={() => void runExposureTest()}
            >
              {expBusy ? 'Comparing…' : 'Compare exposures'}
            </button>
            {expRun && (
              <div className="run-result">
                <strong>
                  {expRun.ok
                    ? (expRun.better === 'manual' ? 'These settings measured MORE'
                       : expRun.better === 'default' ? 'The camera\'s own settings measured more'
                       : 'Too close to call')
                    : 'Refused'}
                </strong>
                {expRun.summary && <p className="muted small">{expRun.summary}</p>}
                {expRun.reason && !expRun.ok && <p className="warn">{expRun.reason}</p>}
                {expRun.regimes?.length ? (
                  <ul>
                    {expRun.regimes.map((r) => (
                      <li key={r.label} className={r.ok ? (r.unseen ? 'muted' : 'ok') : 'warn'}>
                        {r.label === 'manual' ? 'These settings' : 'Camera\'s own'}:{' '}
                        {r.ok ? `weight ${r.weight}${r.unseen ? ' — saw nothing' : ''}` : r.reason}
                      </li>
                    ))}
                  </ul>
                ) : null}
                {expRun.notes?.length ? (
                  <ul className="muted small">
                    {expRun.notes.map((n) => <li key={n}>{n}</li>)}
                  </ul>
                ) : null}
              </div>
            )}
          </div>
        </section>
      </div>

      {/* THE UNATTENDED HALF, below the room he is looking at: the same runs,
        * declared as a list and executed by a capture client on a machine
        * with a camera. It is a REPORT here — every refusal on that path is
        * a sentence, and this is the surface a human reads it on. */}
      <UnattendedCard />
    </div>
  );
}
