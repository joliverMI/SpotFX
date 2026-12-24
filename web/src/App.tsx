import { useEffect } from 'react';
import { Routes, Route, useLocation } from 'react-router-dom';
import NavBar from './components/NavBar';
import TopBar from './components/TopBar';
import { ToastProvider } from './components/Toast';
import NowPlayingPage from './nowplaying/NowPlayingPage';
import DebugPage from './debug/DebugPage';
import DevicesPage from './devices/DevicesPage';
import ColorSetsPage from './colorsets/ColorSetsPage';
import SettingsPage from './settings/SettingsPage';
import TimingVizPage from './timingviz/TimingVizPage';
import HelpPage from './help/HelpPage';

const PAGE_TITLES: [string, string][] = [
  ['/now', 'Now Playing'],
  ['/debug', 'Debug'],
  ['/devices', 'Devices'],
  ['/color-sets', 'Color Sets'],
  ['/settings', 'Settings'],
  ['/timing', 'Timing'],
  ['/help', 'Help'],
];

/** The SPA serves one index.html — keep the tab title in sync per route. */
function usePageTitle() {
  const { pathname } = useLocation();
  useEffect(() => {
    const hit = PAGE_TITLES.find(([prefix]) => pathname.startsWith(prefix));
    document.title = `SpotFX — ${hit?.[1] ?? 'Now Playing'}`;
  }, [pathname]);
}

export default function App() {
  usePageTitle();
  return (
    <>
      <ToastProvider>
      <NavBar />
      <TopBar />
      <main>
        <Routes>
          {/* Now Playing is the home page: the authoring pages this app
              opened on (Events, the Event editor, Profile Builder, Scenes,
              Set Lists, Triggerless) were SPECTRA's job long before this
              cleanup, and went with the old world (the Admiral,
              2026-12-24). Their APIs stay — SPECTRA reads them; see
              data/legacy-cleanup/inventory.md. */}
          <Route path="/" element={<NowPlayingPage />} />
          <Route path="/now" element={<NowPlayingPage />} />
          <Route path="/debug" element={<DebugPage />} />
          <Route path="/devices" element={<DevicesPage />} />
          <Route path="/color-sets" element={<ColorSetsPage />} />
          <Route path="/settings" element={<SettingsPage />} />
          <Route path="/timing" element={<TimingVizPage />} />
          <Route path="/help" element={<HelpPage />} />
        </Routes>
      </main>
      </ToastProvider>
    </>
  );
}
