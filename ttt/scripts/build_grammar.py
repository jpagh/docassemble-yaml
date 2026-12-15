"""Package the shared TextMate grammars for the ttt editor.

ttt loads TextMate grammars through its own registry and does not discover
external ``injectionSelector`` grammars from ``editor.grammars`` entries. The
shared sources stay canonical in ``grammars/textmate/``; this script emits the
packaging copies used by the ttt grammar plugin:

* ``docassemble.tmLanguage.json`` is the docassemble YAML grammar with the
  shipped Python/Mako/Jinja injection rules merged into its top-level
  ``injections`` map.
* ``mako.tmLanguage.json`` and ``jinja.tmLanguage.json`` are the shared
  grammars the resulting includes load as external dependencies.

Run after editing the shared grammars::

    uv run --no-project python ttt/scripts/build_grammar.py
"""

from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
TEXTMATE_SOURCES = REPO_ROOT / "grammars" / "textmate"
DEFAULT_OUTPUT = REPO_ROOT / "ttt" / "syntaxes"

# The shared Python injection comes from the VS Code extension, where
# ``source.yaml`` resolves to VS Code's built-in YAML grammar. In this packaging
# the docassemble grammar is the YAML grammar, so point those includes at it.
INCLUDE_REWRITES = {
    "source.yaml": "source.docassemble.yaml",
    "source.yaml#comment": "#comment",
}


def _render(grammar: dict[str, Any]) -> str:
    return json.dumps(grammar, indent=2, ensure_ascii=False) + "\n"


def _rewrite_includes(node: Any) -> None:
    if isinstance(node, dict):
        include = node.get("include")
        if isinstance(include, str) and include in INCLUDE_REWRITES:
            node["include"] = INCLUDE_REWRITES[include]
        for value in node.values():
            _rewrite_includes(value)
    elif isinstance(node, list):
        for value in node:
            _rewrite_includes(value)


def packaged_grammars() -> dict[str, str]:
    """Return the ttt grammar packaging copies keyed by file name."""
    yaml_grammar = json.loads((TEXTMATE_SOURCES / "yaml.tmLanguage.json").read_text())
    mako_grammar = json.loads((TEXTMATE_SOURCES / "mako.tmLanguage.json").read_text())
    jinja_grammar = json.loads((TEXTMATE_SOURCES / "jinja.tmLanguage.json").read_text())

    injections: dict[str, Any] = {}
    for name in (
        "python-injection.json",
        "mako-injection.json",
        "jinja-injection.json",
    ):
        injection = json.loads((TEXTMATE_SOURCES / name).read_text())
        patterns = copy.deepcopy(injection["patterns"])
        _rewrite_includes(patterns)
        injections[injection["injectionSelector"]] = {"patterns": patterns}

    root = copy.deepcopy(yaml_grammar)
    root["name"] = "Docassemble"
    root["fileTypes"] = ["yml", "yaml"]
    root["injections"] = injections

    return {
        "docassemble.tmLanguage.json": _render(root),
        "mako.tmLanguage.json": _render(mako_grammar),
        "jinja.tmLanguage.json": _render(jinja_grammar),
    }


def sync(check: bool = False) -> None:
    grammars = packaged_grammars()
    stale: list[Path] = []
    for name, expected in grammars.items():
        target = DEFAULT_OUTPUT / name
        if check:
            if not target.exists() or target.read_text() != expected:
                stale.append(target)
        else:
            DEFAULT_OUTPUT.mkdir(parents=True, exist_ok=True)
            target.write_text(expected)

    if check:
        expected_names = set(grammars)
        actual_names = (
            {path.name for path in DEFAULT_OUTPUT.glob("*.tmLanguage.json")}
            if DEFAULT_OUTPUT.is_dir()
            else set()
        )
        extra = sorted(actual_names - expected_names)
        if stale or extra:
            details = [f"{path} is stale" for path in stale]
            details.extend(f"{DEFAULT_OUTPUT / name} is unexpected" for name in extra)
            raise SystemExit("; ".join(details) + "; run mise run //ttt:grammar:sync")
        return

    print(f"wrote {len(grammars)} grammars to {DEFAULT_OUTPUT}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    sync(parser.parse_args().check)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
