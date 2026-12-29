/** /status — app status + the S2 engine surface. Real liveness (per-virtual
 * frame-flush freshness, the named contract) arrives with S3 ownership;
 * this page states what exists now rather than pretending. */
import { HousePageLink } from '../components/TwoSystems';
import HelpLink from '../help/HelpLink';
import { fmtAgo, fmtDuration } from '../lib/time';
import {
  useAppStatus, useEngineStatus, useHouseProgram, useLightSystem, useOwnership, useSequencerStatus,
} from '../queries';

/** The ownership record keeps the code name `spectra` as its owner value,
 * which programs compare; the badge shows the product's name instead. */
function ownerLabel(owner: string): string {
  return owner === 'spectra' ? 'Disco Lights' : owner;
}

/** Which system holds the lights, and the way to the switch between them
 * (the house program's page). */
function SystemRow() {
  const system = useLightSystem();
  const { data: program } = useHouseProgram();
  return (
    <div data-light-system={system}>
      <div className="k">System holding the lights <HelpLink topic="two-systems" /></div>
      {system === undefined ? '…'
        : system === 'new' ? 'The new system — its engine, with the house program'
          : "Today's system — Disco Lights"}
      {' · '}<HousePageLink tab="switch">switch on the house page</HousePageLink>
      {/* The server's error already says so when the program does not answer. */}
      {program?.error ? <div style={{ opacity: 0.7 }}>{program.error}</div>
        : program?.reachable === false && (
          <span style={{ opacity: 0.7 }}> (the house program is not answering)</span>
        )}
    </div>
  );
}

export default function StatusPage() {
  const { data: st } = useAppStatus();
  const { data: seq } = useSequencerStatus();
  const { data: eng } = useEngineStatus();
  const { data: own } = useOwnership();
  const act = own?.activation ?? null;
  const dark = own?.dark_fixtures ?? null;
  const second = own?.second_writers ?? null;

  return (
    <div>
      <div className="card">
        <div className="card-title" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          Disco Lights status <HelpLink topic="status-page" />
        </div>
        {!st ? (
          <div className="empty-note">Loading…</div>
        ) : (
          <div className="meta-grid">
            <div><div className="k">Increment <HelpLink topic="concept-increments" title="What works today" /></div>{st.increment} — evolution engine live (dark against lights)</div>
            <div><div className="k">Scenes</div>{st.scenes}</div>
            <div><div className="k">Light ownership <HelpLink topic="ownership" title="Light ownership & handover" /></div>
              <span className="badge badge-gray" title="One system owns the lights at a time; the S3 handover is the owner's call">
                {ownerLabel(st.light_ownership)}
              </span>
              <HelpLink topic="ownership-record" title="Reading the state" />
              <HelpLink topic="ownership-liveness" title="The liveness endpoint" />
              <HelpLink topic="ownership-handover" title="How the switch works" />
              <HelpLink topic="ownership-resume" title="Restarts while Disco Lights owns" />
            </div>
            <SystemRow />
            <div><div className="k">Lights at {act?.source === 'resume' ? 'restart' : 'take-back'} <HelpLink topic="take-back-skipped-light" title="A light the take-back had to skip" /></div>
              {!act ? (
                <span style={{ opacity: 0.7 }}>— (no activation recorded — Disco Lights is not driving the lights)</span>
              ) : !act.partial ? (
                <span title={act.summary}>all {act.devices_total} lights came up · {fmtAgo(act.age_s)}</span>
              ) : (
                <span>
                  {act.devices_total - act.devices_still_dark}/{act.devices_total} lights up · {fmtAgo(act.age_s)}
                  {act.skipped.length > 0 && (
                    <ul style={{ margin: '4px 0 0', paddingLeft: 18 }}>
                      {act.skipped.map((d) => (
                        <li key={d.device_id} title={`${d.device_id}: ${d.reason}`}>
                          {d.still_dark ? '⚠' : '✓'} <strong>{d.name}</strong> — {d.still_dark ? d.why : `came back ${fmtAgo(d.recovered_age_s)}`}
                          {d.still_dark && <span style={{ opacity: 0.7 }}> · rechecked {fmtAgo(d.last_checked_age_s)}{d.retries > 0 ? `, driver retried ×${d.retries}` : ''}</span>}
                        </li>
                      ))}
                    </ul>
                  )}
                  {Object.keys(act.virtual_gaps).length > 0 && (
                    <ul style={{ margin: '4px 0 0', paddingLeft: 18 }}>
                      {Object.entries(act.virtual_gaps).map(([vid, why]) => (
                        <li key={vid}>⚠ <strong>{vid}</strong> — virtual never came up: {why}</li>
                      ))}
                    </ul>
                  )}
                </span>
              )}
            </div>
            <div><div className="k">Streamed lights dark or not answering <HelpLink topic="dark-fixture-watch" title="A light that is dark or not answering while being streamed to" /></div>
              {!dark || dark.last_sweep_age_s === null ? (
                <span style={{ opacity: 0.7 }}>— (not watching — Disco Lights is not driving the lights)</span>
              ) : dark.fault_count === 0 ? (
                <span title={dark.summary}>none · {dark.summary}</span>
              ) : (
                <span>
                  {dark.fault_count} named · watch swept {fmtAgo(dark.last_sweep_age_s)}
                  <ul style={{ margin: '4px 0 0', paddingLeft: 18 }}>
                    {dark.faults.map((d) => (
                      <li key={d.device_id} title={`${d.device_id}: ${d.reason}`}>
                        ⚠ <strong>{d.name}</strong> — {d.why}
                        <span style={{ opacity: 0.7 }}> · dark for {fmtDuration(d.dark_for_s)}, last confirmed dark {fmtAgo(d.last_checked_age_s)}</span>
                      </li>
                    ))}
                  </ul>
                </span>
              )}
            </div>
            <div><div className="k">Lights painted from another address <HelpLink topic="second-writer-warning" title="A light painted from another address while Disco Lights owns the room" /></div>
              {!second || second.last_pass_age_s === null || second.last_pass?.gate ? (
                <span style={{ opacity: 0.7 }}>— (not checking — {second?.last_pass?.gate ?? 'Disco Lights is not driving the lights'})</span>
              ) : second.warning_count === 0 ? (
                <span title={second.summary}>none · {second.summary}</span>
              ) : (
                <span>
                  {second.warning_count} named · checked {fmtAgo(second.last_pass_age_s)}
                  <ul style={{ margin: '4px 0 0', paddingLeft: 18 }}>
                    {second.warnings.map((w) => (
                      <li key={w.device_id} title={`${w.device_id}: ${w.reason}`}>
                        ⚠ <strong>{w.name}</strong> — {w.why}
                        <span style={{ opacity: 0.7 }}> · seen for {fmtDuration(w.seen_for_s)}, last seen {fmtAgo(w.last_seen_age_s)}
                          {w.clean_passes > 0 && ` · on its way out: clean ${w.clean_passes} of ${second.clear_after_clean_passes} passes in a row`}
                          {/* Not a clean pass and not a finding: nobody can
                            * see this light at all, so the claim stands as
                            * it was. Worth saying, or "last seen" looks
                            * like the other program is still going. */}
                          {w.last_read_age_s > second.pass_sleep_s * 2 &&
                            ` · but not read at all for ${fmtDuration(w.last_read_age_s)} — this says nothing new`}
                          {' '}· nothing is written to the light</span>
                      </li>
                    ))}
                  </ul>
                </span>
              )}
            </div>
            {st.house_plan_problem && (
              <div><div className="k">House plan <HelpLink topic="live-house-plan" /></div>
                ⚠ plan not readable — {st.house_plan_problem}
              </div>
            )}
            <div><div className="k">Music bridge</div>
              {st.bridge_connected ? 'connected (read-only)' : 'down — Energy holds at 0.5 neutral'}
            </div>
            <div><div className="k">Sequencer</div>
              {st.sequencer_enabled ? 'enabled' : 'dark (its own switch, agent-enabled)'}
            </div>
            <div><div className="k">Room journey</div>
              {st.room_journey_degrees_per_min}°/min
              {st.room_wheel_position_deg != null && ` · wheel at ${st.room_wheel_position_deg.toFixed(0)}°`}
            </div>
          </div>
        )}
      </div>
      {eng && (
        <div className="card">
          <div className="card-title" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            Evolution engine <HelpLink topic="engine" />
            {eng.dark && (
              <span className="badge badge-purple"
                title="Every leg and surge is computed and recorded; no write reaches the lights until the S3 handover">
                dark — recording
              </span>
            )}
          </div>
          <div className="meta-grid">
            <div><div className="k">Journey custody</div>
              {eng.conductor.journey.custody === 'scene' ? 'scene OVERRIDE' : 'room'}
              {' '}· {eng.conductor.journey.degrees_per_min}°/min
              {eng.conductor.journey.destination
                && ` · → ${eng.conductor.journey.destination.set_name}`
                + ` ${Math.round(eng.conductor.journey.destination.progress * 100)}%`}
              {eng.conductor.journey.rainbow_paused && ' · 🌈 paused'}
            </div>
            <div><div className="k">Active scene</div>
              {eng.conductor.active_scene?.name ?? '— none yet —'}
              {eng.conductor.mechanisms.length > 0 && ` · ${eng.conductor.mechanisms.length} drift leg(s)`}
            </div>
            <div><div className="k">Leg cadence</div>{eng.conductor.leg_s}s</div>
            <div><div className="k">Bridge</div>
              {eng.bridge.connected ? '● live' : '○ down'}
              {eng.bridge.track?.title && ` · ${eng.bridge.track.title}`}
              {eng.bridge.intensity != null && ` · i=${eng.bridge.intensity.toFixed(2)}`}
            </div>
            <div><div className="k">Surges seen</div>{eng.bridge.counts.responses ?? 0}</div>
            <div><div className="k">Recorded writes</div>{eng.executor.recent_writes.length ? `…${eng.executor.recent_writes[eng.executor.recent_writes.length - 1].seq}` : '0'}</div>
            <div><div className="k">Param watchdog <HelpLink topic="param-watchdog" title="Parameter watchdog — a value left stranded gets put back" /></div>
              {eng.param_watchdog ? (
                <span title="Effect values found stranded away from their baseline with nothing holding them, and put back — see the service log for each one">
                  {eng.param_watchdog.restores_total} restore{eng.param_watchdog.restores_total === 1 ? '' : 's'}
                  {eng.param_watchdog.suspected.length > 0 && ` · ${eng.param_watchdog.suspected.length} suspected`}
                  {eng.param_watchdog.given_up.length > 0 && ` · ${eng.param_watchdog.given_up.length} given up`}
                  {eng.param_watchdog.last_sweep?.skipped && ` · standing down: ${eng.param_watchdog.last_sweep.skipped}`}
                </span>
              ) : '—'}
            </div>
          </div>
        </div>
      )}
      {seq?.last_moment && (
        <div className="card" style={{ fontSize: 13 }}>
          <div className="card-title">Last sequencer moment</div>
          {seq.last_moment.source} → {seq.last_moment.result}
        </div>
      )}
      <p className="empty-note">
        The full status surface — the liveness endpoint serving real
        frame-flush freshness — ships with S3 light ownership.
      </p>
    </div>
  );
}
