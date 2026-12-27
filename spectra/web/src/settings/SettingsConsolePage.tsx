/** /settings — the settings console (standing order 5: "talk to the
 * software; do not build the Admiral a settings page"). The ONLY way
 * anything changes here is the chat — POST /settings-console/message,
 * which runs a small Sonnet-class model whose only two tools are
 * get_settings (read) and set_setting (one validated write). The
 * "Current settings" and "Recent changes" cards below are READ-ONLY
 * telemetry, deliberately not a form: see spectra/services/
 * settings_console.py for why the boundary lives in the mechanism, not
 * a UI convention.
 *
 * Voice: the mic button records with MediaRecorder and POSTs the clip to
 * POST /settings-console/transcribe (never the browser's built-in
 * SpeechRecognition, which would ship his voice to a third-party cloud
 * and foreclose ever routing it to a local transcriber instead). The
 * transcript lands in the text box for review, not auto-sent — one extra
 * seam against a mis-transcribed word before it ever reaches the model.
 * Server-side transcription is unwired tonight (services/transcription.py)
 * — the button is real; its current failure is a stated toast, not a
 * silent no-op. */
import { useEffect, useRef, useState } from 'react';
import { useToast } from '../components/Toast';
import HelpLink from '../help/HelpLink';
import { formatAppliedStatus, formatPreview, formatRejectedStatus, sonicErrorDetail } from '../lib/sonicPreview';
import { uuid } from '../lib/uid';
import {
  useSendSettingsMessage, useSettingsLog, useSettingsRegistry,
  useTranscribeSettingsAudio, useUndoLastSetting,
} from '../queries';
import type { SettingsChatMessage, SettingValue } from '../types';
import Icon from '../components/Icon';
import RoomCard from './RoomCard';
import ScenesDropsCard from './ScenesDropsCard';
import SecondAccountCard from './SecondAccountCard';
import WordTestModeCard from './WordTestModeCard';

function formatValue(spec: SettingValue): string {
  const { value, kind, unit } = spec;
  if (value == null) return '—';
  if (kind === 'bool') return value ? 'On' : 'Off';
  if (kind === 'enum') return String(value);
  if (kind === 'color') return String(value);
  if (kind === 'float' && spec.min === 0 && spec.max === 1) {
    return `${Math.round(Number(value) * 100)}%`;
  }
  return unit ? `${value} ${unit}` : String(value);
}

function fmtAgo(tsMs: number): string {
  const s = Math.max(0, Math.round((Date.now() - tsMs) / 1000));
  if (s < 60) return `${s}s ago`;
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  return `${Math.round(s / 3600)}h ago`;
}

function fmtChangeValue(v: unknown): string {
  if (typeof v === 'boolean') return v ? 'On' : 'Off';
  if (v == null) return '—';
  return String(v);
}

export default function SettingsConsolePage() {
  const toast = useToast();
  const { data: registry } = useSettingsRegistry();
  const { data: log } = useSettingsLog();
  const send = useSendSettingsMessage();
  const undo = useUndoLastSetting();
  const transcribe = useTranscribeSettingsAudio();

  const [sessionId, setSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<SettingsChatMessage[]>([]);
  const [text, setText] = useState('');
  const [recording, setRecording] = useState(false);
  const mediaRef = useRef<{ recorder: MediaRecorder; chunks: BlobPart[] } | null>(null);
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight });
  }, [messages]);

  async function handleSend(overrideText?: string) {
    const toSend = (overrideText ?? text).trim();
    if (!toSend || send.isPending) return;
    setMessages((m) => [...m, { id: uuid(), role: 'user', text: toSend }]);
    setText('');
    try {
      const result = await send.mutateAsync({ session_id: sessionId, text: toSend });
      setSessionId(result.session_id);
      setMessages((m) => [...m, { id: uuid(), role: 'assistant', text: result.reply }]);
      // The definitive "did it work" line — built server-side from real
      // structured fields, never the model's own prose (see
      // SonicChatPopover.tsx's matching comment for the incident this
      // answers).
      const statusLines = [
        ...result.changes.map((c) => `✓ ${formatAppliedStatus(c)}`),
        ...(result.rejected ?? []).map((c) => `✗ ${formatRejectedStatus(c)}`),
      ];
      if (statusLines.length > 0) {
        setMessages((m) => [...m, { id: uuid(), role: 'status', text: statusLines.join('\n') }]);
      }
      if (result.changes.length > 0) {
        toast(result.changes.map(formatAppliedStatus).join(' '), 'success');
        // Sonic is one backend reachable from both pages — a scene edit
        // made from here still deserves the same real-data preview the
        // Scenes-page popover shows (scene_console.py's _diff_scenes).
        const previewLines = result.changes.map(formatPreview).filter((p): p is string => !!p);
        if (previewLines.length > 0) {
          setMessages((m) => [...m, { id: uuid(), role: 'preview', text: previewLines.join('\n\n') }]);
        }
      }
    } catch (err) {
      setMessages((m) => [...m, {
        id: uuid(), role: 'assistant',
        text: "Couldn't reach Sonic — see the toast for why.",
      }]);
      // The server's own refusal sentence, not a hard-coded hint that's
      // wrong for whichever backend ("api" vs "cli") actually refused —
      // see sonicErrorDetail's own docstring for the 2026-11-02 incident
      // this answers.
      toast(`Sonic unavailable — ${sonicErrorDetail(err)}`, 'error');
    }
  }

  async function handleUndo() {
    try {
      // undo_last_change() re-applies the previous value through
      // apply_change() itself, so the response IS a forward change: its
      // own new_value is what the setting is now, i.e. what we went
      // "back to" — old_value here is the (about-to-be-undone) value the
      // undo call saw on entry, not the target.
      const result = await undo.mutateAsync();
      toast(`Undid ${result.key}: back to ${fmtChangeValue(result.new_value)}`, 'success');
    } catch {
      toast('Nothing to undo', 'info');
    }
  }

  async function toggleRecording() {
    if (recording) {
      mediaRef.current?.recorder.stop();
      setRecording(false);
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia) {
      toast('This browser has no microphone access — type your request instead', 'info');
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const chunks: BlobPart[] = [];
      // Negotiate explicitly rather than trusting the browser default —
      // this IS the wire contract a second ship's local-Whisper bridge
      // builds against (see spectra/services/transcription.py's docstring):
      // webm/opus, and the Blob's type below is the recorder's own
      // negotiated mimeType, never a hardcoded guess that could drift
      // from what was actually encoded.
      const mimeType = MediaRecorder.isTypeSupported('audio/webm;codecs=opus')
        ? 'audio/webm;codecs=opus' : undefined;
      const recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
      recorder.ondataavailable = (e) => chunks.push(e.data);
      recorder.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        const blob = new Blob(chunks, { type: recorder.mimeType || 'audio/webm' });
        try {
          const result = await transcribe.mutateAsync(blob);
          setText((t) => (t ? `${t} ${result.text}` : result.text));
        } catch (err) {
          const message = err instanceof Error ? err.message : '';
          if (message.includes('502')) {
            toast("Voice request dropped — the transcriber ignored the vocabulary hint", 'error');
          } else {
            toast("Voice isn't wired up yet — type your request", 'info');
          }
        }
      };
      mediaRef.current = { recorder, chunks };
      recorder.start();
      setRecording(true);
    } catch {
      toast('Microphone permission denied', 'error');
    }
  }

  return (
    <div className="settings-console">
      {/* THE PAGE HAS A TITLE and the cards run in the approved mockup's
        * own order — Room, Scenes & drops, then Sonic at the BOTTOM
        * (design-fidelity pass, 2026-10-14 — audit S1: the live page had
        * no title and put the Sonic console first, so the two direct
        * cards the plan put on this page were below the fold). */}
      <div className="settings-page-title" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
        <Icon name="settings" size={20} /> Settings
        <HelpLink topic="install-on-phone" title="Install Disco Lights on your phone" />
      </div>

      {/* Two direct-control cards (UI declutter plan §3/§9, decided yes) —
        * a stated exception to "talk to Sonic, no forms": these are
        * controls that already lived in the top bar as direct UI, just
        * relocated here, never a new kind of control invented for this
        * page. */}
      <RoomCard />
      <ScenesDropsCard />
      {/* The second Spotify account's switch (2026-11-01, his ask) — the
        * one control for a barrier the server enforces below every caller
        * (fx/second_account.py); see the card's own docstring. */}
      <SecondAccountCard />
      {/* WORD TEST MODE (2026-11-17) — the switch he asked for, on the page
        * he asked for it on ("Settings, no auto off"). Above Sonic, like
        * the other direct cards; see WordTestModeCard.tsx. */}
      <WordTestModeCard />

      <div className="card settings-console-chat">
        <div className="card-title" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          Sonic — settings console <HelpLink topic="settings-console" />
          <HelpLink topic="sonic-unavailable" title="If Sonic says it's unavailable" />
        </div>
        <div className="settings-console-messages" ref={scrollRef}>
          {messages.length === 0 ? (
            <p className="empty-note">
              Tell it what to change — "turn brightness down to 40%", "switch scene changes to
              transitions only", "turn ambient on and make it warm white". Sonic can also manage
              flares, scene settings, and create new scenes — chat with it from the Scenes page
              for that.
            </p>
          ) : (
            messages.map((m) => (
              <div key={m.id} className={`settings-console-msg settings-console-msg-${m.role}`}>
                {m.text}
              </div>
            ))
          )}
          {send.isPending && <div className="settings-console-msg settings-console-msg-assistant empty-note">…</div>}
        </div>
        <div className="settings-console-input-row">
          <button
            className={recording ? 'danger' : ''}
            title={recording ? 'Stop recording' : 'Record a voice request'}
            onClick={toggleRecording}
            disabled={send.isPending}
          >
            {recording ? '■' : '🎤'}
          </button>
          <HelpLink topic="settings-console-voice" title="Voice: the mic button" />
          <input
            type="text"
            placeholder="Type a settings request…"
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') void handleSend(); }}
            disabled={send.isPending}
          />
          <button className="primary" onClick={() => void handleSend()} disabled={send.isPending || !text.trim()}>
            Send
          </button>
        </div>
      </div>

      <div className="card">
        <div className="card-title">
          Current settings <HelpLink topic="settings-console-scope" title="What it can change here" />
        </div>
        {!registry ? (
          <p className="empty-note">Loading…</p>
        ) : (
          <div className="settings-console-values">
            {registry.settings.map((s) => (
              <div className="settings-console-value" key={s.key} title={s.description}>
                <span className="settings-console-value-label">{s.label}</span>
                {s.kind === 'color' && s.value ? (
                  <span
                    className="settings-console-swatch"
                    style={{ background: String(s.value) }}
                  />
                ) : null}
                <span className="settings-console-value-num">{formatValue(s)}</span>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="card">
        <div className="card-title" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          Recent changes
          <button onClick={() => void handleUndo()} disabled={undo.isPending || !log?.length}>
            Undo last
          </button>
        </div>
        {!log?.length ? (
          <p className="empty-note">Nothing changed yet.</p>
        ) : (
          <div className="settings-console-log">
            {log.map((entry) => (
              <div className={`settings-console-log-row${entry.undone ? ' settings-console-log-undone' : ''}`} key={entry.id}>
                <span className="settings-console-log-key">{entry.key}</span>
                <span>{fmtChangeValue(entry.old_value)} → {fmtChangeValue(entry.new_value)}</span>
                <span className="settings-console-log-source">{entry.source}</span>
                <span className="settings-console-log-ago">{fmtAgo(entry.ts_ms)}</span>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
