"""Validate the generated ttt grammar packaging copies and plugin manifest."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

PACK = Path(__file__).resolve().parents[1]
ROOT = PACK.parent
sys.path.insert(0, str(PACK / "scripts"))

from build_grammar import packaged_grammars


class TTTGrammarTests(unittest.TestCase):
    def test_committed_grammars_are_current(self) -> None:
        expected = packaged_grammars()
        committed = {
            path.name: path.read_text()
            for path in (PACK / "syntaxes").glob("*.tmLanguage.json")
        }
        self.assertEqual(set(committed), set(expected))
        self.assertEqual(committed, expected)

    def test_root_grammar_merges_injections(self) -> None:
        root = json.loads((PACK / "syntaxes/docassemble.tmLanguage.json").read_text())
        self.assertEqual(root["scopeName"], "source.docassemble.yaml")
        self.assertEqual(root["name"], "Docassemble")
        self.assertEqual(root["fileTypes"], ["yml", "yaml"])
        injections = root["injections"]
        self.assertEqual(
            set(injections),
            {
                "L:source.docassemble.yaml",
                "R:source.docassemble.yaml -comment",
                "L:source.docassemble.yaml -comment",
            },
        )
        self.assertEqual(
            injections["R:source.docassemble.yaml -comment"]["patterns"],
            [{"include": "source.mako"}],
        )
        self.assertEqual(
            injections["L:source.docassemble.yaml -comment"]["patterns"],
            [{"include": "source.jinja"}],
        )
        python_patterns = injections["L:source.docassemble.yaml"]["patterns"]
        serialized = json.dumps(python_patterns)
        self.assertIn("#comment", serialized)
        self.assertIn("source.docassemble.yaml", serialized)
        self.assertNotIn("source.yaml", serialized)

    def test_mako_and_jinja_copies_match_shared_sources(self) -> None:
        for name in ("mako.tmLanguage.json", "jinja.tmLanguage.json"):
            packaged = json.loads((PACK / "syntaxes" / name).read_text())
            canonical = json.loads((ROOT / "grammars/textmate" / name).read_text())
            self.assertEqual(packaged, canonical, name)

    def test_plugin_manifest_lists_existing_grammars(self) -> None:
        manifest = json.loads((PACK / "plugin.ttt.json").read_text())
        self.assertEqual(manifest["name"], "ttt-lang-docassemble")
        grammars = manifest["grammars"]
        self.assertEqual(len(grammars), 3)
        paths = [PACK / grammar["path"] for grammar in grammars]
        self.assertTrue(all(path.is_file() for path in paths), paths)
        root = grammars[0]
        self.assertEqual(root["language"], "Docassemble")
        self.assertEqual(root["fileTypes"], ["yml", "yaml"])
        self.assertEqual(
            {grammar["path"] for grammar in grammars},
            {
                "syntaxes/docassemble.tmLanguage.json",
                "syntaxes/mako.tmLanguage.json",
                "syntaxes/jinja.tmLanguage.json",
            },
        )


if __name__ == "__main__":
    unittest.main()
