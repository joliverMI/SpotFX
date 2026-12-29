/** THE TWO SYSTEMS, as the pages say them. Today's system is Disco Lights
 * driving the lights itself; the new system is the other engine holding
 * them, with the house program running house lighting
 * (spectra/services/light_system.py). The switch between them is on the
 * house program's own page, so every page that names a system links there.
 * On today's system these lines draw nothing, so those pages look as they
 * always have. */
import type { ReactNode } from 'react';
import HelpLink from '../help/HelpLink';
import { housePageUrl, type HousePageTab } from '../house/houseProgramPage';
import { useHouseProgram, useLightSystem } from '../queries';

/** A link to the house program's page, or to one of its tabs, or the
 * words alone while its address is not known yet. */
export function HousePageLink({ tab, children }: { tab?: HousePageTab; children: ReactNode }) {
  const { data } = useHouseProgram();
  const href = housePageUrl(data, tab);
  if (!href) return <>{children}</>;
  return (
    <a href={href} {...(tab === 'switch' ? { 'data-house-switch': '' } : { 'data-house-page': '' })}>
      {children}
    </a>
  );
}

/** One line under a page's title while the new system holds the lights:
 * what on the page needs today's system, and why. */
export function NeedsTodaysSystem({ what, why }: { what: string; why: string }) {
  const system = useLightSystem();
  if (system !== 'new') return null;
  return (
    <p className="warn small" role="note" data-needs-today>
      ⚠ {what} needs today&apos;s system: {why}{' '}
      <HousePageLink tab="switch">Switch systems on the house page</HousePageLink>{' '}
      <HelpLink topic="needs-todays-system" />
    </p>
  );
}

/** The Devices page's and AV Sync's line: whose lights are being edited,
 * from the listing's own `system`, so it names the system the saves go to. */
export function EditingSystemLine({ system }: { system: 'today' | 'new' | undefined }) {
  if (system !== 'new') return null;
  return (
    <div className="badge badge-purple" role="note" data-editing-system
         style={{ display: 'inline-block', whiteSpace: 'normal', marginBottom: 8 }}>
      Editing the new system&apos;s lights — saves go to its engine, not to today&apos;s system.{' '}
      <HelpLink topic="devices-two-systems" />
    </div>
  );
}

/** The House page's pointer while the new system holds the lights: the
 * house program runs house lighting there, from its own page, and keeps
 * its own copy of the modes and seasons this page edits. */
export function HousePagePointer() {
  const system = useLightSystem();
  if (system !== 'new') return null;
  return (
    <div className="card" role="note" data-house-pointer>
      The new system holds the lights, so the house program runs house lighting, from its
      own page: <HousePageLink>open the house page</HousePageLink>. Changes made
      here are today&apos;s system&apos;s; the house program takes them only when it next
      copies from Disco Lights. Sonic&apos;s house commands go to the house program directly.{' '}
      <HelpLink topic="two-systems" />
    </div>
  );
}
