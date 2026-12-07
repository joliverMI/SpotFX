"""WHAT THE SYNCED VIDEO RECORDER NEEDS, AND WHAT IT MUST NEVER CARRY.

THE HONEST FRAME FIRST: the package being ABSENT is not a failure. SPECTRA
runs, serves the Record page and records the house audio without
`vlad-capture-avsync`; only the job that lines a phone video up needs it,
that job runs in a separate worker process, and a missing package is a
stated refusal on the page. So this script exits 0 whether or not the
package is installed, and SAYS which it found.

What it does fail for is an invariant of THIS repository being broken:

  1. THE PIN IS A HASH, AND NOTHING ELSE. `requirements-recorder.txt`
     names exactly one requirement, by `file://` URL with a `--hash=`
     sha256. No git URL, no index, no credential, no `http(s)://`: the
     package is private source and this repository is public.
  2. NO WHEEL AND NO PACKAGE SOURCE IS COMMITTED HERE. No `.whl` is
     tracked anywhere in the tree, and no file of VLAD's package has been
     copied in beside our own code.
  3. THE PIN CARRIES NO HOME DIRECTORY. The wheel's location is an
     environment variable, so this public file points at nobody's home.
  4. THE LIVE PROCESS DOES NOT NEED THE PACKAGE. `recorder_jobs` and
     `recorder_runner` are imported with `vlad_capture_avsync` BLOCKED at
     the meta path, the way a machine without it would refuse. If they
     still import, the package genuinely lives in the child alone.
  5. THE ONLY IMPORT SITE IS THE WORKER'S `load_package()`. The name is
     allowed to appear in exactly one module of ours.
  6. THE HOST BINARIES ARE NAMED. `ffmpeg`/`ffprobe` with `libx264` and
     `zscale` are what the share copy of HDR phone video needs; a missing
     one is reported, and reported as a HOST fact rather than a pip one.

Run from the repo root:  .venv/bin/python scripts/check_recorder_deps.py
No network, no recording, no light, no room.
"""
from __future__ import annotations

import importlib
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
print = __import__("functools").partial(print, flush=True)     # noqa: A001

REQUIREMENTS = ROOT / "requirements-recorder.txt"
PACKAGE = "vlad_capture_avsync"
DISTRIBUTION = "vlad-capture-avsync"
#: The one module of ours that may name the package at all.
IMPORT_SITE = ROOT / "spectra" / "recorder_worker" / "job.py"
#: What the live process imports, and must import without the package.
LIVE_MODULES = ("spectra.services.recorder_jobs",
                "spectra.services.recorder_runner",
                "spectra.recorder_worker.outcome")

FAILURES: list[str] = []


def check(cond, label):
    if not cond:
        FAILURES.append(label)
        print(f"FAIL: {label}")
        return False
    print(f"ok: {label}")
    return True


def note(text):
    print(f"  - {text}")


class _Blocker:
    """Refuse a named import, the way a machine without it would."""

    def __init__(self, blocked):
        self.blocked = set(blocked)
        self.hit: list[str] = []

    def find_module(self, name, path=None):               # legacy hook
        return self.find_spec(name, path)

    def find_spec(self, name, path=None, target=None):
        top = name.split(".")[0]
        if top in self.blocked:
            self.hit.append(name)
            raise ImportError(
                f"{name} is blocked by check_recorder_deps.py: the live "
                f"SPECTRA process may not need VLAD's package")
        return None


def requirement_lines() -> list[str]:
    text = REQUIREMENTS.read_text()
    joined = re.sub(r"\\\s*\n", " ", text)
    return [line.strip() for line in joined.splitlines()
            if line.strip() and not line.strip().startswith("#")]


def main() -> int:
    print("== 1. the pin is one wheel, by hash, and nothing else ==")
    lines = requirement_lines()
    check(len(lines) == 1,
          f"requirements-recorder.txt names exactly one requirement: "
          f"{len(lines)}")
    line = lines[0] if lines else ""
    check(line.startswith(f"{DISTRIBUTION} @ file://"),
          f"and it is {DISTRIBUTION} from a local file:// wheel")
    hashes = re.findall(r"--hash=sha256:([0-9a-f]{64})", line)
    check(len(hashes) == 1, f"pinned by exactly one sha256: {len(hashes)}")
    if hashes:
        note(f"sha256 {hashes[0]}")
    text = REQUIREMENTS.read_text()
    check("--require-hashes" in text,
          "the file tells the installer to use --require-hashes, which is "
          "what makes the pin bite")
    bad = [word for word in ("git+", "https://", "http://", "@github.com",
                             "token", "password")
           if word in line]
    check(not bad,
          f"no git URL, no index and no credential in the requirement: "
          f"{bad or 'none'}")

    print("\n== 2. no wheel and no package source is committed here ==")
    try:
        tracked = subprocess.run(["git", "ls-files"], cwd=ROOT, text=True,
                                 capture_output=True, check=True).stdout.split()
    except Exception as exc:                               # noqa: BLE001
        tracked = []
        note(f"git ls-files unavailable ({exc}); skipping the tracked-file check")
    wheels = [f for f in tracked if f.endswith((".whl", ".tar.gz"))]
    check(not wheels, f"no wheel or sdist is tracked in this repository: "
                      f"{wheels or 'none'}")
    copied = [f for f in tracked
              if PACKAGE in f or "vlad_capture" in f or "vlad-capture/" in f]
    check(not copied,
          f"no file of VLAD's package has been copied into the tree: "
          f"{copied or 'none'}")

    print("\n== 3. the pin carries no home directory ==")
    check("${" in line and "$HOME" not in line,
          "the wheel's directory is an environment variable, so this public "
          "file names nobody's home")
    check(not re.search(r"/home/[a-z]", line),
          "and no /home path is in the requirement line itself")

    print("\n== 4. the live process does not need the package ==")
    for mod in list(sys.modules):
        if mod.split(".")[0] in ("spectra", "fx", PACKAGE):
            del sys.modules[mod]
    blocker = _Blocker({PACKAGE})
    sys.meta_path.insert(0, blocker)
    try:
        for name in LIVE_MODULES:
            importlib.import_module(name)
        check(True, f"{len(LIVE_MODULES)} live modules import with "
                    f"{PACKAGE} unavailable")
    except ImportError as exc:
        check(False, f"a live module needs VLAD's package: {exc}")
    finally:
        sys.meta_path.remove(blocker)
    check(not blocker.hit,
          f"and nothing in them even TRIED to import it: "
          f"{blocker.hit or 'none attempted'}")
    check(not any(name.split(".")[0] == PACKAGE for name in sys.modules),
          "sys.modules carries no part of it after those imports")

    print("\n== 5. the only import site is the worker's load_package() ==")
    # An IMPORT, not a mention: the modules above discuss the package at
    # length on purpose, and prose is not a dependency. This looks for the
    # statement itself, and for the dynamic spelling a source grep for
    # "import vlad" would miss.
    importing = re.compile(
        rf"(^\s*(?:import|from)\s+{PACKAGE}\b"
        rf"|import_module\s*\(\s*[\"']{PACKAGE})", re.M)
    offenders = []
    for path in sorted(ROOT.glob("spectra/**/*.py")):
        if path == IMPORT_SITE:
            continue
        if importing.search(path.read_text()):
            offenders.append(str(path.relative_to(ROOT)))
    check(not offenders,
          f"only {IMPORT_SITE.relative_to(ROOT)} imports the package: "
          f"{offenders or 'nothing else does'}")
    check(len(importing.findall(IMPORT_SITE.read_text())) == 1,
          "and it does so exactly once")
    check("def load_package" in IMPORT_SITE.read_text(),
          "and it names it inside load_package(), which turns an ImportError "
          "into the page's own sentence")

    print("\n== 5b. the worker needs none of the server to word a result ==")
    # The child runs in the live venv, which has everything — so this is
    # not about what is installed. It is about the worker being able to
    # write a SENTENCE into its own result.json without importing the
    # engine, the API or numpy: that is why the failure table lives in
    # `recorder_worker/outcome.py` and not in `recorder_jobs`.
    for mod in list(sys.modules):
        if mod.split(".")[0] in ("spectra", "fx"):
            del sys.modules[mod]
    server_only = {"fastapi", "starlette", "uvicorn", "pydantic",
                   "pydantic_settings", "numpy", "scipy", "librosa", "PIL",
                   "soundfile", "sounddevice", "anthropic", "mcp", "spotipy",
                   "voluptuous", "aiofiles", "markdown", "aubio", PACKAGE}
    blocker = _Blocker(server_only)
    sys.meta_path.insert(0, blocker)
    try:
        importlib.import_module("spectra.recorder_worker.job")
        importlib.import_module("spectra.recorder_worker.__main__")
        check(True, f"the worker's own modules import with "
                    f"{len(server_only)} packages unavailable")
    except ImportError as exc:
        check(False, f"the worker needs a server package to start: {exc}")
    finally:
        sys.meta_path.remove(blocker)

    print("\n== 6. the host's own tools ==")
    for binary in ("ffmpeg", "ffprobe"):
        where = shutil.which(binary)
        if where:
            note(f"{binary}: {where}")
        else:
            note(f"{binary}: NOT on PATH — a job would refuse with "
                 f"\"the video tools are not installed\" (a host fact, not "
                 f"a pip one)")
    for feature, flag in (("libx264", "-encoders"), ("zscale", "-filters")):
        if not shutil.which("ffmpeg"):
            continue
        try:
            out = subprocess.run(["ffmpeg", "-hide_banner", flag], text=True,
                                 capture_output=True, timeout=30).stdout
        except Exception:                                  # noqa: BLE001
            out = ""
        note(f"ffmpeg {feature}: {'yes' if feature in out else 'NO (the share '
             f'copy of HDR video needs it)'}")

    print("\n== 7. is the package installed on THIS interpreter? ==")
    try:
        from importlib.metadata import version

        installed = version(DISTRIBUTION)
    except Exception:                                      # noqa: BLE001
        installed = None
    if installed is None:
        print(f"NOT INSTALLED — and that is not a failure. SPECTRA runs, "
              f"serves the Record page and records the house audio without "
              f"it; a video job refuses with the sentence that names what is "
              f"absent. To install it, read the header of "
              f"requirements-recorder.txt.")
    else:
        print(f"installed: {DISTRIBUTION} {installed}")
        module = importlib.import_module(PACKAGE)
        for name in ("produce", "align"):
            note(f"{name}(): {'present' if hasattr(module, name) else 'MISSING'}")
        cli = shutil.which("vlad-avsync")
        note(f"vlad-avsync: {cli or 'not on PATH (the worker calls produce() '
             'from Python, so this is informational)'}")
        expected = hashes[0] if hashes else None
        if expected and installed != "0.2.0":
            note(f"NOTE: the pin names the wheel this repository was built "
                 f"against; {installed} is installed. Check "
                 f"requirements-recorder.txt and the interface document "
                 f"agree.")

    print()
    if FAILURES:
        print(f"FAILED {len(FAILURES)} check(s):\n  " + "\n  ".join(FAILURES))
        return 1
    print("ALL RECORDER DEPENDENCY CHECKS PASSED")
    return 0


if __name__ == "__main__":
    status = 1
    try:
        status = main()
    except BaseException:
        import traceback
        traceback.print_exc()
    os._exit(status)
