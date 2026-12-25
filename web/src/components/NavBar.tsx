import { Link, useLocation } from 'react-router-dom';
import { useSettings } from '../api/queries';
import { confirmLeave } from '../lib/unsavedGuard';

/** All pages live in the SPA; Timing follows the show_advanced setting.
 *
 * The authoring links (Events, Profile Builder, Scenes, Set Lists,
 * Triggerless) are gone with the authoring world — SPECTRA owns all of it
 * (the Admiral, 2026-12-24). What is left is what only this app does:
 * Now Playing, Colour Sets, Devices, Timing, Debug, Settings. */
export default function NavBar() {
  const { pathname } = useLocation();
  const { data: settings } = useSettings();
  const cls = (match: (p: string) => boolean) => (match(pathname) ? 'active' : '');
  return (
    // Capture-phase so the unsaved-changes guard runs before any Link handler.
    <nav onClickCapture={(e) => {
      const a = (e.target as HTMLElement).closest('a');
      if (a && new URL(a.href).pathname !== window.location.pathname && !confirmLeave()) {
        e.preventDefault();
        e.stopPropagation();
      }
    }}>
      <span className="logo">SpotFX</span>
      <Link to="/now" className={cls((p) => p === '/now' || p === '/')}>Now Playing</Link>
      <Link to="/color-sets" className={cls((p) => p === '/color-sets')}>Color Sets</Link>
      <Link to="/devices" className={cls((p) => p === '/devices')}>Devices</Link>
      {!!settings?.show_advanced && (
        <Link to="/timing" className={cls((p) => p === '/timing')}>Timing</Link>
      )}
      <Link to="/debug" className={cls((p) => p === '/debug')}>Debug</Link>
      <Link to="/settings" className={cls((p) => p === '/settings')}>Settings</Link>
      <Link to="/help" className="help-link" title="Help" aria-label="Help">?</Link>
    </nav>
  );
}
