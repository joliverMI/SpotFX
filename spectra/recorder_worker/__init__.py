"""THE SYNCED VIDEO RECORDER'S WORKER (wave 3, rows W3.1/W3.2 of
`data/spectra-video-recorder-plan/report.md`) — the process that turns an
uploaded phone video plus its house recording into the finished video.

IT RUNS AS A CHILD AND NOWHERE ELSE: `python -m spectra.recorder_worker
<job-dir>`, spawned by `spectra/services/recorder_runner.py`. The live
SPECTRA process is the room's render loop and engine; a whole-recording
FFT and two ffmpeg passes inside it would stall the room
(`docs/SPECTRA_PROCESS_SPLIT.md`, the 9.7 s freeze). The child is also
the only clean way to keep VLAD's package OUT of the live process: a
missing package is a STATED refusal here, and `sys.modules` in the live
process never carries `vlad_capture_avsync` either way
(`tests/test_recorder_worker.py` asserts exactly that).

THE ARITHMETIC IS NOT SPECTRA'S. Matching, muxing and checking belong to
`vlad-capture-avsync` (VLAD, interface 0.2.0). This package makes ONE
call — `produce(video, recording, out)` — on the WHOLE UNCUT recording,
reads `reason_code` to tell a refusal from a failure, and words the
outcome. It never pre-cuts the recording (a rival outside the cut would
go unseen, VLAD's answer 4), never passes `--tap-early` (a measured
offset already contains the 150 ms), and never asks for the light
cross-check (`--lights`): light matching placed an approved clip 0.99 s
wrong and cannot place a clip at all.

THE MODULES:

    outcome.py   PURE, stdlib only, imported by BOTH processes: the
                 package's `reason_code` -> the recorder's own code and
                 sentence, and the confidence arithmetic the page shows.
    job.py       the job itself, run in the child: probe, one `produce`
                 call, `result.json` + `progress.json` + `log.txt`.
    __main__.py  the entry point and its exit codes.

`outcome.py` is the only module of this package the live process may
import, and it imports nothing of VLAD's.
"""
