"""The messages Disco Lights' Python side sends say Disco Lights.

The Python half of scripts/check_disco_lights_name.mjs (Javi's ask,
2026-12-27, docs/SPECTRA_SPEC.md D9: change the name a person reads and
nothing a program reads). It reads every string literal of the product's
Python code, f-strings included, and fails on any "Spectra" (any case) that
is not one of the typed leftovers below.

Not read: docstrings and log calls (the name stays in logs), and tests/ and
scripts/, which no page shows.

Run: python scripts/check_disco_lights_name_python.py [repository root]
"""
from __future__ import annotations

import ast
import re
import sys
from collections import Counter
from pathlib import Path

PRODUCT_FOLDERS = ("api", "capture_lane", "fx", "jukebox_guest", "models",
                   "ops", "routers", "services", "spectra")
TOP_LEVEL = ("main.py", "config.py")

# (kind, pattern): a name passes only when it lies inside a match.
ALLOWED_LEFTOVERS = [
    ("address", r"https?://[^\s\"'`)<]+|/spectra\b[^\s\"'`)<]*"),
    ("path", r"(?:[\w.-]+/)+[\w.-]*spectra[\w.-]*|[\w.-]*spectra[\w.-]*(?:/[\w.-]+)+"),
    ("file-or-unit", r"[\w-]*spectra[\w-]*\.(?:py|md|json|ts|tsx|service)\b"),
    ("setting", r"\bSPECTRA_(?:[A-Z0-9_]+|\{\})"),
    ("module", r"\bspectra(?:\.[a-z_]+)+\b"),
    ("ha-script", r"\bscript\.tv_open_spectra\b"),
    # The Spectra service (the loopback door the crew calls) and its own
    # access switch keep their name, header and program name.
    ("spectra-service", r"\b[Ss]pectra service\b|\bSpectra crew\b|X-Spectra-Service"),
    ("program-id", r"\bspectra-(?:capture-client|av-sync(?:-final)?|room-map|\{\})"),
    # One sentence of Sonic's prompt names the old name, so Sonic knows it
    # when someone says it.
    ("old-name", r"\bSpectra is Disco Lights' old name\b"),
    # The app name the service's `under`/`app` argument accepts.
    ("app-argument", r"\bname spectra or spotfx\b"),
    # A value written into the house's event record.
    ("stored-value", r"^spectra \(it answered\)$"),
    # Release step labels that only ever reach the log.
    ("log-label", r"^spectra (?:hue release fade|live stack)$"),
    ("code-identifier", r"\w+spectra\w*|spectra\w+"),
]
NAME = re.compile(r"(?<![A-Za-z])spectra", re.I)
# A whole string that is one token is a key a program reads; the bare
# product word on its own is a label and still fails.
IDENTIFIER = re.compile(r"[\w.:/-]+")
BARE_PRODUCT_WORD = ("SPECTRA", "Spectra")
LOG_METHODS = {"debug", "info", "warning", "error", "exception", "critical", "log"}


def messages(tree: ast.AST):
    """(line, text, is the liveness "app" value) for every string a person
    could be shown."""
    skip: set[int] = set()
    app_values: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            skip.add(id(node.value))
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
              and node.func.attr in LOG_METHODS
              and "log" in ast.unparse(node.func.value).lower()):
            skip.update(id(inner) for inner in ast.walk(node))
        elif isinstance(node, ast.JoinedStr):
            skip.update(id(part) for part in node.values)
        elif isinstance(node, ast.Dict):
            app_values.update(
                id(value) for key, value in zip(node.keys, node.values)
                if isinstance(key, ast.Constant) and key.value == "app")
    for node in ast.walk(tree):
        if id(node) in skip:
            continue
        if isinstance(node, ast.JoinedStr):
            text = "".join(str(p.value) if isinstance(p, ast.Constant) else "{}"
                           for p in node.values)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value
        else:
            continue
        yield node.lineno, text, id(node) in app_values


def check(root: Path) -> tuple[list[str], Counter]:
    files = [root / name for name in TOP_LEVEL]
    for folder in PRODUCT_FOLDERS:
        files += sorted(p for p in (root / folder).rglob("*.py")
                        if "node_modules" not in p.parts)
    failures: list[str] = []
    kinds: Counter = Counter()
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for line, text, is_app_value in messages(tree):
            if not NAME.search(text):
                continue
            if IDENTIFIER.fullmatch(text) and text not in BARE_PRODUCT_WORD:
                kinds["whole-string key"] += 1
                continue
            if is_app_value and text == "SPECTRA":
                kinds["liveness app value"] += 1
                continue
            spans = [(kind, m.start(), m.end()) for kind, pattern in ALLOWED_LEFTOVERS
                     for m in re.finditer(pattern, text)]
            for hit in NAME.finditer(text):
                kind = next((k for k, start, end in spans
                             if start <= hit.start() and hit.end() <= end), None)
                if kind:
                    kinds[kind] += 1
                    continue
                near = " ".join(text[max(0, hit.start() - 60):hit.start() + 60].split())
                failures.append(f"{path.relative_to(root).as_posix()}:{line}: …{near}…")
    return sorted(failures), kinds


def main() -> int:
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent
    failures, kinds = check(root)
    print("Allowed leftovers found, by kind:")
    for kind, count in sorted(kinds.items()):
        print(f"  {kind}: {count}")
    if failures:
        print(f"\n✗ {len(failures)} place(s) a person reads still say Spectra:")
        for failure in failures:
            print(f"  {failure}")
        return 1
    print("\n✓ the Python messages say Disco Lights wherever a person reads the name")
    return 0


if __name__ == "__main__":
    sys.exit(main())
