#!/usr/bin/env python3
"""Copy a handbook source folder into the Spectra service's one served
handbook directory (`ops.spectra_service.config.HANDBOOK_DIR`), so the
`infinitary` account reads a scanned, published copy and never the live
source folder.

Javi-run only; nothing in this repository calls it.  Dry run by default —
pass `--apply` to actually write.

Before a file is copied it is scanned for anything key-shaped: a named
secret assignment (`token=...`, `password: ...`, ...) or an opaque value
shaped like a real key (a JWT, a GitHub/Anthropic/Slack/AWS token, a PEM
private-key header, or a long opaque mixed-character run) — the same
predicates `ops/spectra_service/redact.py` hides values with, but only
line by line and word by word: the redactor also reads JSON, so it can
still hide a value on a page this scan lets through.  A file that fails
the scan is REFUSED — not copied, not redacted, not truncated — because a
handbook page is meant to be read whole; if it carries something
key-shaped the fix is to edit the source, not to publish a mangled copy.

Only markdown and plain-text files are copied (`.md`, `.txt`); anything
else in the source folder is skipped and named.  `--apply` replaces the
destination directory's contents with exactly this run's copied files
(a file removed from the source does not linger in the published copy).
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ops.spectra_service import config as conf
from ops.spectra_service import redact

COPYABLE = (".md", ".txt")

#: A `name = value` / `name: value` line whose name says the value is a
#: secret — the same shape `redact.scrub_text` hides, used here to REFUSE
#: the whole file rather than hide the one line.
ASSIGNED = re.compile(r"\A\s*(?:export\s+)?[\"']?[A-Za-z_][\w.-]*[\"']?\s*[=:]\s*(.+?)\s*,?\Z")


def secrets_in(text):
    """The reasons this text is refused, or `[]` when it is clean."""
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        assigned = ASSIGNED.match(line)
        if assigned and redact.SECRET_NAME.search(line[:assigned.start(1)]):
            found.append(f"line {number}: secret-named assignment")
            continue
        for shape in redact.KEY_SHAPES:
            if shape.search(line):
                found.append(f"line {number}: key-shaped value")
                break
        else:
            for word in stripped.split():
                if redact.looks_like_key(word):
                    found.append(f"line {number}: key-shaped value")
                    break
    return found


def source_files(source):
    """Every file under `source`, relative path -> absolute path, sorted."""
    found = {}
    for folder, _folders, names in os.walk(source):
        for name in sorted(names):
            path = os.path.join(folder, name)
            rel = os.path.relpath(path, source)
            found[rel] = path
    return dict(sorted(found.items()))


def plan(source, dest):
    """What this run would do: `(copy, skip, refuse)`, each a list of
    `(relative_path, reason)` for `skip`/`refuse`, just `relative_path` for
    `copy`."""
    copy, skip, refuse = [], [], []
    for rel, path in source_files(source).items():
        if not rel.lower().endswith(COPYABLE):
            skip.append((rel, "not markdown/text"))
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as file:
                text = file.read()
        except OSError as error:
            skip.append((rel, f"unreadable: {type(error).__name__}"))
            continue
        reasons = secrets_in(text)
        if reasons:
            refuse.append((rel, "; ".join(reasons)))
            continue
        copy.append(rel)
    return copy, skip, refuse


def apply(source, dest, copy):
    """Replace `dest`'s contents with exactly `copy`'s files from `source`."""
    if os.path.isdir(dest):
        shutil.rmtree(dest)
    os.makedirs(dest, exist_ok=True)
    for rel in copy:
        target = os.path.join(dest, rel)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copyfile(os.path.join(source, rel), target)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("source", help="the handbook source folder to publish")
    parser.add_argument("--dest", default=conf.HANDBOOK_DIR,
                         help="the served directory (default: the service's HANDBOOK_DIR)")
    parser.add_argument("--apply", action="store_true", help="actually write; default is dry run")
    args = parser.parse_args(argv)

    source = os.path.abspath(os.path.expanduser(args.source))
    dest = os.path.abspath(os.path.expanduser(args.dest))
    if not os.path.isdir(source):
        print(f"no such source folder: {source}", file=sys.stderr)
        return 1

    copy, skip, refuse = plan(source, dest)

    mode = "APPLYING" if args.apply else "DRY RUN"
    print(f"{mode}: {source} -> {dest}")
    for rel in copy:
        print(f"  copy:   {rel}")
    for rel, reason in skip:
        print(f"  skip:   {rel} ({reason})")
    for rel, reason in refuse:
        print(f"  REFUSE: {rel} ({reason})")

    if args.apply:
        apply(source, dest, copy)
        print(f"wrote {len(copy)} file(s) to {dest}")
    else:
        print(f"would write {len(copy)} file(s); re-run with --apply to publish")

    return 1 if refuse else 0


if __name__ == "__main__":
    raise SystemExit(main())
