"""`python -m spectra.recorder_worker <job-dir>` — the worker's entry
point, and the only way this package is ever run.

ITS EXIT CODE IS A CONVENIENCE, NOT THE ANSWER: `result.json` in the job
directory is the answer, written whatever happens, including a crash. The
live process reads that file and never infers an outcome from the exit
code alone — a worker killed outright (a timeout, an OOM kill) leaves no
result at all, and the live process has its own sentence for that.

    0   the job finished and the files are good
    2   the job refused, or failed, with a reason written down
    64  this module was called wrongly (no job directory)

It takes NO other arguments. Every number a job needs — the paths, the
tolerance, his pass mark — is in `job.json`, so a job can be re-read and
understood by anybody who finds the directory later.
"""
from __future__ import annotations

import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    if len(args) != 1:
        print(f"usage: python -m {__package__} <job-dir>", file=sys.stderr)
        return 64
    job_dir = Path(args[0])
    if not job_dir.is_dir():
        print(f"{job_dir}: no such job directory", file=sys.stderr)
        return 64

    from spectra.recorder_worker import job as job_module

    result = job_module.run(job_dir)
    if not result.get("ok"):
        print(f"{result.get('reason_code')}: {result.get('detail')}",
              file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
