"""
A study belongs to the exact strategy code and settings that produced it.

The fingerprint is a SHA-256 over:
  - the strategy and study code (STRATEGY_FILES), each parsed into a Python syntax tree with comments, docstrings and
    plain string constants removed (so a reworded message or comment does not count as a change, but any change to
    logic, numbers, conditions or names does), written in a fixed form (canonical) that is identical on every Python
    version, so the check gives the same answer on Python 3.11, 3.12 and 3.13;
  - the daily preset (config/presets/assistant_daily.yaml) parsed as YAML (layout and comments do not count);
  - the evidence trade files themselves (byte hash), so a replaced or edited study is caught too.
reports/studies/provenance.json records the fingerprint the evidence was checked against and the commit it came from.
If the code or the evidence changes, the fingerprint no longer matches: the study no longer describes the running
strategy and the strategy drops to PROVISIONALLY_VALIDATED until the study is re-run and the record updated
(python -m app.hybrid.provenance --record).
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
from functools import lru_cache
from pathlib import Path

import yaml

from app.config import PROJECT_DIR, REPORTS_DIR

BACKEND = Path(__file__).resolve().parents[2]
STRATEGY_FILES = ("app/assistant/context.py", "app/assistant/detectors.py", "app/assistant/engine.py",
                  "app/assistant/study.py", "app/market/indicators.py", "app/research/structure.py",
                  "app/research/scalp.py")
PRESET = "config/presets/assistant_daily.yaml"
EVIDENCE = ("portfolio_trades_XAUUSD.json", "portfolio_trades_BTCUSD.json", "portfolio_trades_ETHUSD.json")
RECORD = REPORTS_DIR / "studies" / "provenance.json"


class _Strip(ast.NodeTransformer):
    def visit_Constant(self, node):
        return ast.copy_location(ast.Constant(value=""), node) if isinstance(node.value, str) else node

    def visit_JoinedStr(self, node):
        return ast.copy_location(ast.Constant(value=""), node)


def canonical(node) -> object:
    """A plain-data form of a syntax tree that is the same on every Python version.

    ast.dump's text changed between versions (3.13 leaves out empty and default fields, newer versions add fields such
    as type_params), so hashing it made the same code look "changed" on another Python. Here each node is its type
    name plus only the fields that hold something, in the node's field order: an empty list, None or a field a newer
    Python added but this code does not use never enters the hash."""
    if isinstance(node, ast.AST):
        out = [type(node).__name__]
        for field in node._fields:
            value = getattr(node, field, None)
            if value is None or value == []:
                continue
            out.append([field, canonical(value)])
        return out
    if isinstance(node, list):
        return [canonical(v) for v in node]
    if isinstance(node, (str, int, float, complex, bool, bytes)) or node is Ellipsis:
        return [type(node).__name__, repr(node)]
    return [type(node).__name__]


def code_hash(source: str) -> str:
    """SHA-256 of the code's syntax tree, without comments, docstrings or plain strings, the same on any Python."""
    tree = _Strip().visit(ast.parse(source))
    return hashlib.sha256(json.dumps(canonical(tree), separators=(",", ":")).encode()).hexdigest()


def preset_hash(text: str) -> str:
    return hashlib.sha256(json.dumps(yaml.safe_load(text), sort_keys=True, default=str).encode()).hexdigest()


def fingerprint(read=None) -> dict:
    """read(relative_path) -> text; by default the working tree."""
    read = read or (lambda p: (BACKEND / p).read_text() if p.startswith("app/") else (PROJECT_DIR / p).read_text())
    parts = {p: code_hash(read(p)) for p in STRATEGY_FILES}
    parts[PRESET] = preset_hash(read(PRESET))
    for e in EVIDENCE:
        try:
            parts[f"reports/studies/{e}"] = hashlib.sha256((REPORTS_DIR / "studies" / e).read_bytes()).hexdigest()
        except OSError:
            parts[f"reports/studies/{e}"] = "missing"
    total = hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()
    return {"fingerprint": total, "parts": parts}


@lru_cache(maxsize=1)
def check() -> dict:
    """Does the running code still match the code the evidence was produced with?"""
    now = fingerprint()
    try:
        rec = json.loads(RECORD.read_text())
    except (OSError, ValueError):
        return {"matches": False, "detail": "no provenance record (reports/studies/provenance.json)", "current": now["fingerprint"]}
    changed = [k for k, v in now["parts"].items() if rec.get("parts", {}).get(k) != v]
    return {"matches": not changed and rec.get("fingerprint") == now["fingerprint"],
            "detail": "code, preset and evidence match the recorded study" if not changed else
                      "changed since the study: " + ", ".join(changed),
            "evidence_commit": rec.get("evidence_commit"), "current": now["fingerprint"], "recorded": rec.get("fingerprint")}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--record", action="store_true", help="write the current fingerprint as the checked one")
    ap.add_argument("--commit", default="", help="the commit the evidence was produced at")
    a = ap.parse_args()
    fp = fingerprint()
    if a.record:
        RECORD.write_text(json.dumps({"evidence_commit": a.commit, **fp}, indent=2))
    print(json.dumps(fp, indent=2))
