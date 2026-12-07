"""THE RECORD PAGE (/record — spectra/web/src/record/, wave 2 / rows
W2.1-W2.2 of data/spectra-video-recorder-plan/report.md).

`scripts/check_record_page.mjs` transpiles the page's own words
(recordWords.ts) and mounts the REAL page under jsdom against a recording
fake of SPECTRA's `/api/record` routes — the four cards; Start and Stop
reaching their routes; a refusal rendering the SERVER's sentence with no
status code in front of it; the upload reaching
`POST /record/{rec}/videos` with the file; wave 1's `package_missing`
refusal as a real failure card that offers no synced download and never
shows the job's technical `detail`; a finished job's confidence sentence
and its three downloads; the empty, interrupted and missing-tool states all
DRAWN rather than returned as nothing; and every help topic the page's own
controls name being a real `HELP_SECTIONS` entry. This test runs it so the
proof fires on every full test run.

IT ALSO PROVES WAVE 3's JOB SHAPE (the background dispatch wave 3 added
after this page was built): the live step comes from `video.progress`,
never from the manifest's own `state` — which stays `queued` for a job's
entire run; a job a worker process actually answers for reads Working,
and the SAME `queued` state with no live worker (`video.running: false`)
reads Stalled instead, with its own sentence and its Run/Delete buttons
left live rather than blocked; and `useRecordings`'s own polling cadence —
1 s while any video anywhere in the list is still non-terminal, 10 s
otherwise, mirroring `useRecorderStatus` — is proven both as pure logic
(`recordingsHaveRunningJob`) and as the exact expression `queries.ts`
wires it through.

NO LIVE ACCESS: the check opens no socket at all. `fetch` and
`XMLHttpRequest` are both replaced by recording fakes, so nothing here can
reach the live `spectra.service` on :8010 or its real recordings
(AGENTS.md's first safety rule).

Skipped (not failed) when the frontend toolchain isn't installed — the
same posture as tests/test_absorb_page.py. The script itself skips its
mounted half (only) when the dev-only jsdom is absent.
"""
from __future__ import annotations

import pathlib
import shutil
import subprocess

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = REPO / "scripts" / "check_record_page.mjs"
ESBUILD = REPO / "spectra" / "web" / "node_modules" / ".bin" / "esbuild"


@pytest.mark.skipif(
    not ESBUILD.exists() or shutil.which("node") is None,
    reason="frontend toolchain (node + esbuild in spectra/web) not installed",
)
def test_record_page_renders_the_job_and_every_control_reaches_its_route():
    result = subprocess.run(
        ["node", str(SCRIPT)], cwd=REPO, capture_output=True, text=True, timeout=180,
    )
    assert result.returncode == 0, (
        f"check_record_page.mjs failed:\n{result.stdout}\n{result.stderr}"
    )
