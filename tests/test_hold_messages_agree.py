"""The hold's messages in house-lights and in this port agree.

Intent: SPEC-192 ("house-lights' engine and SpotFX's engine port read hold
messages from one definition, or a check fails when the two copies of kinds,
fields, limits and sentences disagree").

house-lights keeps its copy of the hold in engine/hold_messages.py and the
sentences its hold writes in engine/cover.py. This port keeps the same kinds,
fields, limits and sentences in spectra/engine_port/messages.py. Both house
files are snapshotted under tests/fixtures/house_lights/ (see SOURCE.md) so
this check runs in CI without the other repository. The files are read as
syntax trees and never imported: house-lights' modules need its own package.

Types of fields are not compared; the port's constructors and house-lights'
_check methods each enforce their own.
"""
from __future__ import annotations

import ast
import hashlib
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "house_lights"
HOUSE_HOLD = FIXTURES / "hold_messages.py"
HOUSE_COVER = FIXTURES / "cover.py"
PORT = ROOT / "spectra" / "engine_port" / "messages.py"

# house-lights' constant name -> this port's name for the same value.
LIMITS = {
    "HOLDERS": "HOLDERS",
    "DEFAULT_S": "HOLD_DEFAULT_S",
    "MAX_S": "HOLD_MAX_S",
    "MAX_LEASE_S": "HOLD_MAX_LEASE_S",
    "MIN_LEASE_S": "HOLD_MIN_LEASE_S",
    "HELD_SAYS": "HELD_SAYS",
}
HOLD_KINDS = {"open-hold", "renew-hold", "draw-hold", "end-hold", "get-hold", "hold-result"}
NO_DEFAULT = object()


def _parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _evaluate(node: ast.AST, env: dict):
    return eval(compile(ast.Expression(node), "<hold>", "eval"), {"__builtins__": {}}, dict(env))


def _constants(tree: ast.Module) -> dict:
    """Module-level names whose values evaluate on their own, in file order."""
    env: dict = {}
    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)):
            try:
                env[node.targets[0].id] = _evaluate(node.value, env)
            except Exception:
                continue
    return env


def _kind_classes(tree: ast.Module) -> dict[str, ast.ClassDef]:
    """Each class registered with @_kind("name"), by kind name."""
    out: dict[str, ast.ClassDef] = {}
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        for deco in node.decorator_list:
            if (isinstance(deco, ast.Call) and isinstance(deco.func, ast.Name)
                    and deco.func.id == "_kind" and isinstance(deco.args[0], ast.Constant)):
                out[deco.args[0].value] = node
    return out


def _fields(cls: ast.ClassDef, env: dict) -> list[tuple[str, object]]:
    """(name, default value) of each field, in declaration order."""
    fields = []
    for stmt in cls.body:
        if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            default = NO_DEFAULT if stmt.value is None else _evaluate(stmt.value, env)
            fields.append((stmt.target.id, default))
    return fields


def _fragments(cls: ast.ClassDef) -> list[str]:
    """The sentence pieces a class's _check writes, without the field prefix."""
    pieces = []
    for fn in cls.body:
        if isinstance(fn, ast.FunctionDef) and fn.name == "_check":
            for node in ast.walk(fn):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    text = node.value
                    if ": " in text and " " not in text.split(": ", 1)[0]:
                        text = text.split(": ", 1)[1]
                    text = text.strip()
                    if len(text) >= 8 and " " in text:
                        pieces.append(text)
    return pieces


def test_snapshot_is_the_recorded_copy():
    """Intent: SPEC-192. The snapshot's digests are the ones SOURCE.md records."""
    source = (FIXTURES / "SOURCE.md").read_text(encoding="utf-8")
    for path in (HOUSE_HOLD, HOUSE_COVER):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        assert digest in source, f"{path.name} changed without SOURCE.md"


def test_hold_kinds_and_fields_agree():
    """Intent: SPEC-192. Each hold kind has the same fields, in the same order, with the same defaults."""
    house_env = _constants(_parse(HOUSE_HOLD))
    port_tree = _parse(PORT)
    port_env = _constants(port_tree)
    house = _kind_classes(_parse(HOUSE_HOLD))
    port = _kind_classes(port_tree)

    assert set(house) == HOLD_KINDS, "house-lights' hold kinds changed; update HOLD_KINDS and the port"
    for kind in sorted(HOLD_KINDS):
        assert kind in port, f"the port has no {kind!r} kind"
        assert _fields(port[kind], port_env) == _fields(house[kind], house_env), kind


def test_limits_and_holders_agree():
    """Intent: SPEC-192. The holders and the hold's length and lease limits are the same values."""
    house_env = _constants(_parse(HOUSE_HOLD))
    port_env = _constants(_parse(PORT))
    for house_name, port_name in LIMITS.items():
        assert house_name in house_env, f"house-lights no longer defines {house_name}"
        assert port_name in port_env, f"the port no longer defines {port_name}"
        assert port_env[port_name] == house_env[house_name], f"{house_name} != {port_name}"


def test_cover_names_and_ended_sentence_agree():
    """Intent: SPEC-192. The holder names and the lapsed sentence are the words house-lights writes."""
    cover_env = _constants(_parse(HOUSE_COVER))
    port_env = _constants(_parse(PORT))
    assert cover_env["NAMES"] == port_env["HOLDER_NAMES"]
    assert port_env["ENDED_SAYS"] in HOUSE_COVER.read_text(encoding="utf-8")


@pytest.mark.parametrize("kind", sorted(HOLD_KINDS))
def test_refusal_sentences_agree(kind):
    """Intent: SPEC-192. Each sentence a house-lights hold message refuses with is one the port's class says too."""
    house = _kind_classes(_parse(HOUSE_HOLD)).get(kind)
    port_source = ast.get_source_segment(PORT.read_text(encoding="utf-8"),
                                         _kind_classes(_parse(PORT))[kind])
    assert port_source is not None
    for piece in _fragments(house):
        assert piece in port_source, f"{kind}: the port does not say {piece!r}"
