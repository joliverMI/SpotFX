"""THE FX IMPORT ALLOWLIST: which files under spectra/ may import the fx
package (the vendored render pipeline) directly.

The music program is to reach a lighting engine only through the engine
port (spectra/engine_port/, docs/agents/engine-port.md). Until every
caller is rerouted, the files that still import fx directly are listed in
spectra/engine_port/fx_imports_allowed.txt, and that list may only shrink.
This check fails when:

  1. a file under spectra/ imports fx and is not on the list;
  2. a file on the list no longer imports fx, or no longer exists — take
     it off, so its place can never hide a new import later;
  3. a file is on the list that was not on it at the branch's merge-base
     with the default branch: nothing is ever added back.

An import is any `import fx...` or `from fx... import ...` statement
wherever it sits (module level, inside a function, under TYPE_CHECKING),
and any importlib.import_module() or __import__() call whose first
argument is a literal naming fx. A module name built at run time is not
seen; nothing under spectra/ builds one.

A base that cannot be read fails the check rather than passing it, as
scripts/check_effect_scene_skills_current.py does. While the list does not
exist at the merge-base yet (the change that adds it), rule 3 has nothing
to compare with and says so.

Usage: python scripts/check_fx_imports.py [--base REF]
"""
from __future__ import annotations

import argparse
import ast
import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
ALLOWLIST = "spectra/engine_port/fx_imports_allowed.txt"
SCANNED = "spectra"
SKIPPED_PARTS = {"node_modules", "__pycache__"}
BASE_REF_CANDIDATES = ("origin/master", "origin/main", "master", "main")

# A caller's own git location must not leak into a check run from inside a
# hook or another repository's process.
_GIT_LOCATION_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
                     "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
                     "GIT_COMMON_DIR", "GIT_PREFIX")


class BaseUnavailable(RuntimeError):
    """The list at the merge-base could not be read — never read as "the
    list did not grow"."""


@dataclass
class Report:
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems

    def render(self) -> str:
        head = ([f"FAIL: {p}" for p in self.problems]
                or ["ok: every direct fx import under spectra/ is on the list"])
        return "\n".join(head + [f"note: {n}" for n in self.notes])


def _names_fx(module: Optional[str]) -> bool:
    return module == "fx" or (module or "").startswith("fx.")


def fx_import_lines(source: str, filename: str = "<source>") -> list[int]:
    """The line of every direct fx import in `source`."""
    lines = []
    for node in ast.walk(ast.parse(source, filename)):
        if isinstance(node, ast.Import):
            if any(_names_fx(alias.name) for alias in node.names):
                lines.append(node.lineno)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and _names_fx(node.module):
                lines.append(node.lineno)
        elif isinstance(node, ast.Call) and node.args:
            func = node.func
            name = (func.attr if isinstance(func, ast.Attribute)
                    else func.id if isinstance(func, ast.Name) else None)
            first = node.args[0]
            if (name in ("import_module", "__import__")
                    and isinstance(first, ast.Constant)
                    and isinstance(first.value, str) and _names_fx(first.value)):
                lines.append(node.lineno)
    return sorted(lines)


def scan(repo_root: Path = REPO_ROOT) -> dict[str, list[int]]:
    """Every file under spectra/ that imports fx directly, with its lines."""
    found = {}
    for path in sorted((repo_root / SCANNED).rglob("*.py")):
        if SKIPPED_PARTS & set(path.relative_to(repo_root).parts):
            continue
        rel = path.relative_to(repo_root).as_posix()
        lines = fx_import_lines(path.read_text(encoding="utf-8"), rel)
        if lines:
            found[rel] = lines
    return found


def parse_allowlist(text: str) -> list[str]:
    entries = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if line:
            entries.append(line)
    return entries


def _git(repo_root: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if k not in _GIT_LOCATION_ENV}
    try:
        return subprocess.run(["git", *args], cwd=repo_root, env=env,
                              capture_output=True, text=True, check=True).stdout
    except FileNotFoundError as exc:
        raise BaseUnavailable(f"git is not available: {exc}") from exc
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or "").strip() or f"exit status {exc.returncode}"
        raise BaseUnavailable(f"`git {' '.join(args)}` failed: {detail}") from exc


def _ref_exists(repo_root: Path, ref: str) -> bool:
    try:
        _git(repo_root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    except BaseUnavailable:
        return False
    return True


def base_allowlist(repo_root: Path = REPO_ROOT,
                   base: Optional[str] = None) -> Optional[list[str]]:
    """The list as it stood at HEAD's merge-base with `base` (default: the
    first of BASE_REF_CANDIDATES that resolves), or None when the list did
    not exist there yet."""
    ref = base or next((c for c in BASE_REF_CANDIDATES if _ref_exists(repo_root, c)), None)
    if ref is None:
        raise BaseUnavailable("no base ref resolves (tried "
                              + ", ".join(BASE_REF_CANDIDATES) + "); pass --base <ref>")
    if not _ref_exists(repo_root, ref):
        raise BaseUnavailable(f"base ref {ref!r} does not resolve to a commit")
    merge_base = _git(repo_root, "merge-base", "HEAD", ref).strip()
    if not merge_base:
        raise BaseUnavailable(f"no merge-base between HEAD and {ref!r}")
    if not _git(repo_root, "ls-tree", "--name-only", merge_base, "--", ALLOWLIST).strip():
        return None
    return parse_allowlist(_git(repo_root, "show", f"{merge_base}:{ALLOWLIST}"))


def evaluate(importers: dict[str, list[int]], allowed: list[str],
             base_allowed: Optional[list[str]], existing: set[str],
             base_error: Optional[str] = None) -> Report:
    report = Report()
    seen = set()
    for entry in allowed:
        if entry in seen:
            report.problems.append(f"{entry} is on {ALLOWLIST} twice")
        seen.add(entry)
    for rel, lines in sorted(importers.items()):
        if rel not in seen:
            report.problems.append(
                f"{rel} imports fx directly (line {', '.join(map(str, lines))}) and is "
                f"not on {ALLOWLIST}; reach the engine through spectra/engine_port "
                f"instead (docs/agents/engine-port.md)")
    for entry in sorted(seen - set(importers)):
        why = "no longer exists" if entry not in existing else "no longer imports fx"
        report.problems.append(f"{entry} {why}; take it off {ALLOWLIST}")
    if base_error is not None:
        report.problems.append(f"the list at the merge-base could not be read, so "
                               f"whether it grew is unchecked: {base_error}")
    elif base_allowed is None:
        report.notes.append(f"{ALLOWLIST} does not exist at the merge-base yet, "
                            "so there is no earlier list to compare with")
    else:
        for entry in sorted(seen - set(base_allowed)):
            report.problems.append(
                f"{entry} was added to {ALLOWLIST}, which may only shrink")
    return report


def run(repo_root: Path = REPO_ROOT, base: Optional[str] = None) -> Report:
    path = repo_root / ALLOWLIST
    if not path.is_file():
        return Report(problems=[f"{ALLOWLIST} is missing"])
    allowed = parse_allowlist(path.read_text(encoding="utf-8"))
    existing = {e for e in allowed if (repo_root / e).is_file()}
    base_allowed, base_error = None, None
    try:
        base_allowed = base_allowlist(repo_root, base)
    except BaseUnavailable as exc:
        base_error = str(exc)
    return evaluate(scan(repo_root), allowed, base_allowed, existing, base_error)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", help="base ref (default: origin/master, origin/main, "
                                       "master or main, the first that resolves)")
    report = run(REPO_ROOT, parser.parse_args(argv).base)
    print(report.render())
    return 0 if report.ok else 1


if __name__ == "__main__":
    sys.exit(main())
