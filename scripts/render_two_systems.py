#!/usr/bin/env python3
"""Picture the pages that change with which system holds the lights, press
their changed controls, and check the request each press sends.

Renders `spectra/web/harness/twosystems.html` — the REAL chrome, ownership
banner and pages against a mocked backend (see that file's header) — in a
headless Chromium, on today's system (Disco Lights driving the lights, and
the lights released) and on the new system (the other engine holding
them), and writes one PNG per view to `--out`.

On the new system it presses each changed control and FAILS unless the
page sent exactly the expected request: the Devices page's save of a
strip's address under the new system's own name for it, its and AV Sync's
timing saves, and the House chip's tap (opens the house program's page),
hold and double tap (each switches the house program, never today's house
lighting). It also checks the words and links each page must carry: the
Status page's system row and its link to the switch, Hue Hold's line, and
the links on the House, Rooms, room effects and night run pages. On
today's system it checks the chip still switches today's house lighting.
Each picture is taken after its press, so it shows what the press left
on the page.

It also fails on a JavaScript error and on a request the mock does not
know. A machine that cannot run it gets exit status SKIPPED, not 0.

Never touches a live service: the harness is served from the built
`harness-dist` by a plain static server on a spare port, the page's own
fetch is mocked before it renders, and the house page the chip opens is
answered inside the browser (CDP Fetch), so no request for it leaves it.

    cd spectra/web && npx vite build --config vite.harness.config.ts
    .venv/bin/python scripts/render_two_systems.py --out <folder>
    # the checks alone, no pictures (what tests/test_two_systems_pages.py runs):
    .venv/bin/python scripts/render_two_systems.py
    # an earlier server's answers (the harness file's header lists them):
    .venv/bin/python scripts/render_two_systems.py --out <folder> --backend master
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_ui_fidelity import (  # noqa: E402
    HARNESS_DIST, REPO, find_chrome, free_port, harness_stale, serve, wait_for_devtools, websockets,
)

WIDTH, HEIGHT = 1280, 900
#: The exit status when this machine cannot run the check (no `websockets`,
#: no harness build or a stale one, no Chromium); the line before it says
#: which, after "SKIP:". tests/test_two_systems_pages.py shows it as a skip,
#: and as a failure in CI, never as a pass.
SKIPPED = 3
#: The house program's port the harness answers with, and so the page the
#: chip's tap opens (the page's address is built from it when no address
#: is set).
PROGRAM_PAGE = "http://127.0.0.1:8738/"

ERROR_TRAP = """
window.__errors = [];
window.addEventListener('error', (e) => window.__errors.push(String(e.message || e)));
window.addEventListener('unhandledrejection', (e) => window.__errors.push('rejection: ' + String(e.reason)));
"""

STAND_IN_PAGE = ("<!doctype html><html><body style='font:16px sans-serif;background:#111;color:#eee;"
                 "padding:40px'><h1>Stand-in for the house program's page</h1>"
                 "<p id='where'></p><script>document.getElementById('where').textContent="
                 "location.href</script></body></html>")


class Browser:
    """One page target over CDP, keeping events (the replies are matched by
    id, so an event arriving between them is never lost)."""

    def __init__(self, ws) -> None:
        self.ws = ws
        self.next_id = 0
        self.waiting: dict[int, asyncio.Future] = {}
        self.opened: list[str] = []
        self.reader = asyncio.create_task(self._read())

    async def _read(self) -> None:
        async for raw in self.ws:
            data = json.loads(raw)
            if "id" in data and data["id"] in self.waiting:
                self.waiting.pop(data["id"]).set_result(data)
            elif data.get("method") == "Fetch.requestPaused":
                p = data["params"]
                # Full Chrome then asks the opened page's origin for
                # /favicon.ico (the headless shell does not). It is answered
                # here too, so it never leaves the browser, but only a
                # document is a page the press opened.
                if p.get("resourceType") != "Document":
                    asyncio.create_task(self.send("Fetch.fulfillRequest", {
                        "requestId": p["requestId"], "responseCode": 404}))
                    continue
                self.opened.append(p["request"]["url"])
                asyncio.create_task(self.send("Fetch.fulfillRequest", {
                    "requestId": p["requestId"], "responseCode": 200,
                    "responseHeaders": [{"name": "Content-Type", "value": "text/html"}],
                    "body": base64.b64encode(STAND_IN_PAGE.encode()).decode()}))

    async def send(self, method: str, params: Optional[dict] = None) -> dict:
        self.next_id += 1
        fut = asyncio.get_running_loop().create_future()
        self.waiting[self.next_id] = fut
        await self.ws.send(json.dumps({"id": self.next_id, "method": method, "params": params or {}}))
        reply = await asyncio.wait_for(fut, 60)
        if "error" in reply:
            raise RuntimeError(f"CDP {method}: {reply['error']}")
        return reply.get("result", {})

    async def eval(self, expr: str):
        r = await self.send("Runtime.evaluate", {"expression": expr, "returnByValue": True,
                                                 "awaitPromise": True})
        if "exceptionDetails" in r:
            raise RuntimeError(f"evaluate failed: {json.dumps(r['exceptionDetails'])[:400]}")
        return r.get("result", {}).get("value")

    async def until(self, expr: str, timeout_s: float = 20.0) -> bool:
        deadline = asyncio.get_running_loop().time() + timeout_s
        while asyncio.get_running_loop().time() < deadline:
            try:
                if await self.eval(expr):
                    return True
            except RuntimeError:
                pass
            await asyncio.sleep(0.2)
        return False

    async def box(self, selector: str) -> dict:
        b = await self.eval(f"""(() => {{
          const el = document.querySelector({json.dumps(selector)});
          if (!el) return null;
          el.scrollIntoView({{block: 'center'}});
          const r = el.getBoundingClientRect();
          return {{x: r.x, y: r.y, width: r.width, height: r.height,
                   pageX: r.x + window.scrollX, pageY: r.y + window.scrollY}};
        }})()""")
        if not b:
            raise RuntimeError(f"nothing on the page matches {selector}")
        return b

    async def mouse(self, kind: str, x: float, y: float) -> None:
        await self.send("Input.dispatchMouseEvent", {
            "type": kind, "x": x, "y": y, "button": "left", "buttons": 1 if kind == "mousePressed" else 0,
            "clickCount": 1})

    async def press(self, selector: str, hold_s: float = 0.05) -> None:
        b = await self.box(selector)
        x, y = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
        await self.mouse("mouseMoved", x, y)
        await self.mouse("mousePressed", x, y)
        await asyncio.sleep(hold_s)
        await self.mouse("mouseReleased", x, y)

    async def shoot(self, out: Path, selector: Optional[str] = None, pad: int = 12) -> None:
        params: dict = {"format": "png"}
        if selector:
            b = await self.box(selector)
            await asyncio.sleep(0.2)
            b = await self.box(selector)
            # A clip is in the document's coordinates, not the viewport's:
            # an element below the fold has been scrolled to, so its viewport
            # position is not where the capture looks.
            params["clip"] = {"x": max(0, b["pageX"] - pad), "y": max(0, b["pageY"] - pad),
                              "width": min(WIDTH, b["width"] + 2 * pad),
                              "height": b["height"] + 2 * pad, "scale": 1}
            params["captureBeyondViewport"] = True
        r = await self.send("Page.captureScreenshot", params)
        out.write_bytes(base64.b64decode(r["data"]))


@dataclass
class View:
    name: str
    query: str
    ready: str
    #: what to press before the picture, and the requests it must send
    act: Optional[Callable[[Browser], Awaitable[None]]] = None
    expect: list[tuple[str, str, object]] = field(default_factory=list)
    #: requests the press must NOT send (a method and path)
    forbid: list[tuple[str, str]] = field(default_factory=list)
    clip: Optional[str] = None
    opens: Optional[str] = None
    #: links the page must carry: a selector and its href
    links: list[tuple[str, str]] = field(default_factory=list)
    #: words the page must show, after the press when there is one (a toast, say)
    shows: Optional[str] = None
    #: a control's title must start with these words: a selector and the words
    titled: Optional[tuple[str, str]] = None

    @property
    def checks(self) -> bool:
        return bool(self.expect or self.forbid or self.links or self.opens
                    or self.shows or self.titled)


CHIP = ".mode-chip-link"
HUE_HOLD = ".ambient-group-btn"
TEXT = "(document.body.textContent || '')"


def loaded(text: str) -> str:
    return f"{TEXT}.includes({json.dumps(text)})"


async def open_hue_hold(b: Browser) -> None:
    await b.press(HUE_HOLD, hold_s=0.8)
    if not await b.until("!!document.querySelector('.top-bar-group-panel, [role=dialog]')", 5):
        raise RuntimeError("the Hue Hold panel did not open on a hold")
    await asyncio.sleep(0.6)


async def type_in(b: Browser, field_id: str, value: str) -> None:
    if not await b.eval(f"!!document.getElementById({json.dumps(field_id)})"):
        raise RuntimeError(f"the page has no {field_id} box")
    await b.eval(f"""(() => {{
      const input = document.getElementById({json.dumps(field_id)});
      const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
      set.call(input, {json.dumps(value)});
      input.dispatchEvent(new Event('input', {{bubbles: true}}));
    }})()""")
    await asyncio.sleep(0.2)


async def click_button(b: Browser, starts: str) -> None:
    await b.eval("[...document.querySelectorAll('button')]"
                 f".find((x) => x.textContent.trim().startsWith({json.dumps(starts)})).click()")
    await asyncio.sleep(0.2)


async def set_timing(b: Browser) -> None:
    await type_in(b, "dev-timing", "-60")
    await click_button(b, "Apply timing")
    await b.until(loaded("on the new system"), 5)
    await asyncio.sleep(0.3)


def save_strip(setting: str) -> Callable[[Browser], Awaitable[None]]:
    """Give the strip another address, by this name of the setting."""
    async def act(b: Browser) -> None:
        await click_button(b, "Strip one")
        await type_in(b, f"dev-field-{setting}", "192.0.2.21")
        await click_button(b, "Save 1 change")
        await b.until(loaded(f"{setting} saved on the new system"), 5)
        await asyncio.sleep(0.3)
    return act


async def open_new_strip(b: Browser) -> None:
    await click_button(b, "+ New")
    await b.eval("""(() => {
      const select = document.getElementById('dev-new-type');
      select.value = 'wled';
      select.dispatchEvent(new Event('change', {bubbles: true}));
      select.closest('.card').setAttribute('data-shot', 'new-device');
    })()""")
    await asyncio.sleep(0.3)


async def apply_first_proposal(b: Browser) -> None:
    await b.eval("[...document.querySelectorAll('button')].find((x) => x.textContent.trim() === 'Apply').click()")
    await b.until(loaded("on the new system"), 5)
    await asyncio.sleep(0.3)


async def hover_chip(b: Browser) -> None:
    c = await b.box(CHIP)
    await b.mouse("mouseMoved", c["x"] + c["width"] / 2, c["y"] + c["height"] / 2)
    if not await b.until("!!document.querySelector('.info-tip-panel')", 5):
        raise RuntimeError("the House chip's tooltip did not open on hover")
    await asyncio.sleep(0.3)


async def tap_chip(b: Browser) -> None:
    await b.press(CHIP)
    await asyncio.sleep(1.2)


async def hold_chip(b: Browser) -> None:
    await b.press(CHIP, hold_s=1.4)
    await asyncio.sleep(0.8)


async def double_tap_chip(b: Browser) -> None:
    await b.press(CHIP)
    await asyncio.sleep(0.12)
    await b.press(CHIP)
    await asyncio.sleep(0.9)


def views(after: bool) -> list[View]:
    status_ready = loaded("Light ownership")
    switch = PROGRAM_PAGE + "#switch"
    out = [
        # ── today's system: as it was, but for the Status row, "Take back"
        # and the Hue area list
        View("today-status", "page=/status", status_ready,
             shows="Today's system — Disco Lights" if after else None,
             links=[("a[data-house-switch]", switch)] if after else []),
        View("today-status-bad-address", "page=/status&house_page=bad", status_ready,
             shows="house_page is a web address, not 'house.example'" if after else None),
        View("today-released-banner", "page=/status&owner=released", status_ready, clip=".release-banner"),
        View("today-devices", "page=/devices", loaded("Timing offset (ms)")),
        View("today-avsync", "page=/avsync", loaded("Proposed equalization"),
             clip="xpath-avsync"),
        View("today-hue-hold", "page=/status", status_ready, act=open_hue_hold, clip=".top-bar-group-panel"),
        View("today-hue-hold-released", "page=/status&owner=released", status_ready, act=open_hue_hold,
             clip=".top-bar-group-panel"),
        View("today-house", "page=/house", loaded("Evening")),
        View("today-rooms", "page=/rooms", loaded("Room one")),
        View("today-night-run", "page=/rooms", loaded("Room one"), clip=".unattended-card"),
        View("today-room-effects", "page=/room-effects", loaded("Dim Wave")),
        View("today-chip-hold", "page=/status", status_ready, act=hold_chip, clip=".one-bar",
             shows="House lighting turned off",
             expect=[("PUT", "/house/settings", {"enabled": False})],
             forbid=[("PUT", "/house-program/settings")]),
        # ── the new system
        View("new-status", "page=/status&owner=engine", status_ready,
             shows="The new system — its engine, with the house program" if after else None,
             links=[("a[data-house-switch]", switch)] if after else []),
        View("new-status-program-down", "page=/status&owner=engine&program=down", status_ready,
             shows="the house program did not answer: connection refused" if after else None),
        View("new-devices", "page=/devices&owner=engine", loaded("Timing offset (ms)"),
             act=set_timing if after else None,
             expect=[("PUT", "/devices/hue-area-one/timing", {"timing_offset_ms": -60})] if after else []),
        View("new-devices-strip", "page=/devices&owner=engine", loaded("Timing offset (ms)"),
             act=save_strip("address" if after else "ip_address"),
             shows="the old address stays in use until the new system next takes the lights"
                   if after else None,
             expect=[("PUT", "/devices/strip-one", {"config": {"address": "192.0.2.21"}})] if after else []),
        View("new-devices-create", "page=/devices&owner=engine", loaded("Timing offset (ms)"),
             act=open_new_strip, clip="[data-shot=new-device]",
             shows="The new system lights only WLED and Hue devices" if after else None),
        View("new-avsync", "page=/avsync&owner=engine", loaded("Proposed equalization"),
             act=apply_first_proposal if after else None, clip="xpath-avsync",
             expect=[("PUT", "/devices/hue-area-one/timing", {"timing_offset_ms": 60})] if after else []),
        View("new-hue-hold", "page=/status&owner=engine", status_ready, act=open_hue_hold,
             clip=".top-bar-group-panel",
             shows="house lighting takes over on the new system" if after else None),
        # The program's mode is Night light and today's is Evening, so the
        # title says whose mode the chip shows.
        View("new-chip", "page=/status&owner=engine", status_ready, act=hover_chip,
             titled=(CHIP, "House program: Night light") if after else None),
        View("new-house", "page=/house&owner=engine", loaded("Evening"),
             links=[("a[data-house-page]", PROGRAM_PAGE)] if after else []),
        View("new-rooms", "page=/rooms&owner=engine", loaded("Room one"),
             links=[("a[data-house-switch]", switch)] if after else []),
        View("new-night-run", "page=/rooms&owner=engine", loaded("Room one"), clip=".unattended-card",
             links=[(".unattended-card a[data-house-switch]", switch)] if after else []),
        View("new-room-effects", "page=/room-effects&owner=engine", loaded("Dim Wave"),
             links=[("a[data-house-switch]", switch)] if after else []),
    ]
    if after:
        out += [
            View("new-devices-left-open", "page=/devices&owner=engine&listed=today",
                 loaded("Timing offset (ms)"), shows="Editing the new system's lights"),
            View("new-chip-tap", "page=/status&owner=engine", status_ready, act=tap_chip,
                 opens=PROGRAM_PAGE, forbid=[("PUT", "/house-program/settings"), ("PUT", "/house/settings")]),
            View("new-chip-hold", "page=/status&owner=engine", status_ready, act=hold_chip,
                 shows="The house program turned off",
                 expect=[("PUT", "/house-program/settings", {"enabled": False})],
                 forbid=[("PUT", "/house/settings")]),
            View("new-chip-double-tap", "page=/status&owner=engine", status_ready, act=double_tap_chip,
                 shows="The house program turned off",
                 expect=[("PUT", "/house-program/settings", {"enabled": False})],
                 forbid=[("PUT", "/house/settings")]),
        ]
    return out


AVSYNC_CARD = """(() => {
  const t = [...document.querySelectorAll('.card-title')].find((x) => x.textContent.includes('Per-device'));
  const card = t && t.closest('.card');
  if (card) card.setAttribute('data-shot', 'avsync');
  return !!card;
})()"""


async def render(out_dir: Optional[Path], backend: str, after: bool, dist: Path = HARNESS_DIST,
                 only: Optional[set[str]] = None) -> int:
    if websockets is None:
        print("SKIP: the `websockets` package is not installed in this interpreter")
        return SKIPPED
    if not (dist / "twosystems.html").is_file():
        print("SKIP: harness-dist/twosystems.html is not built — run "
              "`cd spectra/web && npx vite build --config vite.harness.config.ts`")
        return SKIPPED
    if dist == HARNESS_DIST:
        stale = harness_stale(dist / "twosystems.html", REPO / "spectra/web/harness/twosystems.tsx",
                              REPO / "spectra/web/src")
        if stale is not None:
            print(f"SKIP: stale harness bundle — rebuild (newer than harness-dist/twosystems.html: "
                  f"{stale.relative_to(REPO)})")
            return SKIPPED
    chrome = os.environ.get("CHROME") or find_chrome()
    if chrome is None:
        print("SKIP: no Chromium found (set CHROME to one)")
        return SKIPPED
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
    httpd = serve(dist, free_port())
    base = f"http://127.0.0.1:{httpd.server_address[1]}/spectra/twosystems.html"
    port = free_port()
    profile = tempfile.mkdtemp(prefix="two-systems-chrome-")
    proc = subprocess.Popen(  # noqa: S603
        [chrome, "--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
         "--force-device-scale-factor=1", f"--remote-debugging-port={port}",
         f"--user-data-dir={profile}", f"--window-size={WIDTH},{HEIGHT}",
         # Chrome's headless shell opens no page without one to open.
         "about:blank"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    failures: list[str] = []
    try:
        ws_url = await wait_for_devtools(port)
        async with websockets.connect(ws_url, max_size=64 * 1024 * 1024) as ws:
            b = Browser(ws)
            await b.send("Page.enable")
            await b.send("Runtime.enable")
            await b.send("Page.addScriptToEvaluateOnNewDocument", {"source": ERROR_TRAP})
            await b.send("Emulation.setDeviceMetricsOverride", {
                "width": WIDTH, "height": HEIGHT, "deviceScaleFactor": 1, "mobile": False})
            await b.send("Fetch.enable", {"patterns": [{"urlPattern": PROGRAM_PAGE + "*",
                                                        "requestStage": "Request"}]})
            for v in views(after):
                if only and v.name not in only:
                    continue
                if out_dir is None and not v.checks:
                    continue
                failures += await one(b, base, backend, v, out_dir)
        b.reader.cancel()
    finally:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        proc.wait(timeout=10)
        httpd.shutdown()
        httpd.server_close()
        shutil.rmtree(profile, ignore_errors=True)
    for f in failures:
        print(f"FAIL {f}")
    return 1 if failures else 0


async def one(b: Browser, base: str, backend: str, v: View, out_dir: Optional[Path]) -> list[str]:
    failures: list[str] = []
    b.opened.clear()
    await b.send("Page.navigate", {"url": f"{base}?{v.query}&backend={backend}"})
    if not await b.until(v.ready):
        return [f"{v.name}: the page never showed what it waits for"]
    await asyncio.sleep(1.0)
    await b.eval("window.__requests.length = 0")
    if v.act:
        await v.act(b)
    sent = [] if v.opens else await b.eval("window.__requests.filter((r) => r.method !== 'GET')")
    for method, path, body in v.expect:
        if [method, path, body] not in [[r["method"], r["path"], r.get("body")] for r in sent]:
            failures.append(f"{v.name}: expected {method} {path} {json.dumps(body)}, sent {json.dumps(sent)}")
    for method, path in v.forbid:
        if any(r["method"] == method and r["path"] == path for r in sent):
            failures.append(f"{v.name}: sent {method} {path}, which it must not")
    if v.expect and len(sent) != len(v.expect):
        failures.append(f"{v.name}: expected exactly {len(v.expect)} write(s), sent {json.dumps(sent)}")
    if v.opens is not None:
        if b.opened != [v.opens]:
            failures.append(f"{v.name}: expected the tap to open {v.opens}, opened {b.opened}")
        await b.until("document.title !== 'two systems harness'", 5)
    if v.shows is not None and not await b.until(loaded(v.shows), 5):
        failures.append(f"{v.name}: the page never said {v.shows!r}")
    if v.titled is not None:
        got = await b.eval(f"document.querySelector({json.dumps(v.titled[0])})?.title ?? ''")
        print(f"    title: {got}")
        if not got.startswith(v.titled[1]):
            failures.append(f"{v.name}: {v.titled[0]}'s title is {got!r}, not {v.titled[1]!r}…")
    for selector, href in v.links:
        got = await b.eval(f"document.querySelector({json.dumps(selector)})?.href ?? null")
        if got != href:
            failures.append(f"{v.name}: {selector} links to {got}, not {href}")
    clip = v.clip
    if clip == "xpath-avsync":
        await b.eval(AVSYNC_CARD)
        clip = "[data-shot=avsync]"
    out = out_dir / f"{v.name}.png" if out_dir is not None else None
    if out is not None:
        await b.shoot(out, None if v.opens else clip)
    if not v.opens:
        errors = await b.eval("window.__errors")
        unknown = await b.eval("window.__unmocked")
        if errors:
            failures.append(f"{v.name}: JavaScript errors {errors}")
        if unknown:
            failures.append(f"{v.name}: requests the mock does not know {sorted(set(unknown))}")
    print(f"{'✗' if failures else '✓'} {v.name}" + (f" → {out}" if out else ""))
    if sent and (v.expect or v.forbid):
        print(f"    sent: {json.dumps(sent)}")
    if v.opens:
        print(f"    opened: {b.opened}")
    return failures


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path,
                    help="the folder the pictures go to; without it only the views that "
                         "check something run, and nothing is saved")
    ap.add_argument("--backend", choices=("branch", "master"), default="branch",
                    help="whose server answer the Hue area list shows while released")
    ap.add_argument("--before", action="store_true",
                    help="picture only, for a build of the pages before this change: "
                         "presses and links that only exist after it are skipped")
    ap.add_argument("--dist", type=Path, default=HARNESS_DIST,
                    help="the built harness to serve (a build of another version's pages)")
    ap.add_argument("--only", default="",
                    help="comma-separated view names to take, instead of every view")
    args = ap.parse_args()
    only = {n for n in args.only.split(",") if n} or None
    return asyncio.run(render(args.out, args.backend, after=not args.before,
                              dist=args.dist, only=only))


if __name__ == "__main__":
    sys.exit(main())
