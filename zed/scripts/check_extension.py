"""Validate the Zed extension manifest, queries, detection cases, and Wasm build."""

from __future__ import annotations

import bisect
import ctypes
import json
import re
import shutil
import subprocess
import tempfile
import tomllib
from pathlib import Path

import tree_sitter
import tree_sitter_yaml

ZED_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = ZED_DIR.parent

EXPECTED_LANGUAGES = {
    "docassemble": {
        "name": "Docassemble",
        "grammar": "jinja",
        "hidden": False,
        "path_suffixes": ["dyml"],
    },
    "docassemble_yaml": {
        "name": "Docassemble YAML",
        "grammar": "yaml",
        "hidden": True,
        "path_suffixes": [],
    },
    "docassemble_mako": {
        "name": "Docassemble Mako",
        "grammar": "mako",
        "hidden": True,
        "path_suffixes": [],
    },
}

JINJA_TAG_RE = re.compile(rb"(\{%[\s\S]*?%\}|\{\{[\s\S]*?\}\}|\{#[\s\S]*?#\})")

# Targeted edge cases shared across YAML-only and combined Jinja+YAML checks:
# validation code, on change block, js show if, Mako in field label key,
# code containing ${...}, YAML/Markdown ## headings, and top-level Jinja
# macros / macro calls (# use jinja).
EDGE_YAML = b"""# use jinja
---
## YAML heading comment
validation code: |
  if x == "${not_mako}":
    validation_error("bad")
---
on change:
  client_name: |
    normalized = client_name.strip()
---
question: Welcome
subquestion: |
  ## Markdown Heading
  {# real jinja comment #}
  Hello {{ client_name }}
fields:
  - What is ${ user }'s name?: user_name
    js show if: val("show_name") == "yes"
---
{% macro review_item(idx, label) -%}
  - fields:
      - M.parties[{{ idx }}].name
    label: Edit
    button: |
      ${review_button(
        question = \"\"\"Section - {{ label }}\"\"\",
        value = M.parties[{{ idx }}].name,
      )}
{%- endmacro %}
---
id: review edit
review:
  {{ review_item(0, "Petitioner") }}
  - fields:
      - M.other
    label: Edit
"""


def check_manifest_and_configs() -> None:
    manifest = tomllib.loads((ZED_DIR / "extension.toml").read_text(encoding="utf-8"))
    assert manifest["id"] == "docassemble", manifest
    assert manifest["schema_version"] == 1, manifest

    grammars = manifest.get("grammars", {})
    assert set(grammars) == {"yaml", "mako", "jinja"}, grammars
    for grammar_name, entry in grammars.items():
        assert entry.get("repository", "").startswith("https://"), (grammar_name, entry)
        assert entry.get("rev") or entry.get("commit"), (grammar_name, entry)

    servers = manifest.get("language_servers", {})
    assert "docassemble-lsp" in servers, servers
    server = servers["docassemble-lsp"]
    assert server["languages"] == ["Docassemble"], server
    assert server["language_ids"] == {"Docassemble": "docassemble"}, server

    actual_language_dirs = {
        path.name for path in (ZED_DIR / "languages").iterdir() if path.is_dir()
    }
    assert actual_language_dirs == set(EXPECTED_LANGUAGES), (
        actual_language_dirs,
        set(EXPECTED_LANGUAGES),
    )

    for dir_name, expected in EXPECTED_LANGUAGES.items():
        config_path = ZED_DIR / "languages" / dir_name / "config.toml"
        config = tomllib.loads(config_path.read_text(encoding="utf-8"))
        assert config["name"] == expected["name"], (dir_name, config)
        assert config["grammar"] == expected["grammar"], (dir_name, config)
        assert bool(config.get("hidden", False)) is expected["hidden"], (
            dir_name,
            config,
        )
        suffixes = config.get("path_suffixes", [])
        assert suffixes == expected["path_suffixes"], (dir_name, suffixes)
        # Never hijack ordinary YAML files globally.
        assert "yml" not in suffixes and "yaml" not in suffixes, (dir_name, suffixes)

    print("PASS: Zed extension manifest and language configs are valid")


def _ranges_excluding_jinja(source: bytes) -> list[tree_sitter.Range]:
    """Compute included_ranges for YAML with Jinja tags excluded."""
    line_starts = [0]
    idx = 0
    while (nl := source.find(b"\n", idx)) != -1:
        line_starts.append(nl + 1)
        idx = nl + 1

    def point_at(byte_offset: int) -> tuple[int, int]:
        row = bisect.bisect_right(line_starts, byte_offset) - 1
        return (row, byte_offset - line_starts[row])

    ranges: list[tree_sitter.Range] = []
    pos = 0
    for match in JINJA_TAG_RE.finditer(source):
        if match.start() > pos:
            ranges.append(
                tree_sitter.Range(
                    point_at(pos), point_at(match.start()), pos, match.start()
                )
            )
        pos = match.end()
    if pos < len(source):
        ranges.append(
            tree_sitter.Range(point_at(pos), point_at(len(source)), pos, len(source))
        )
    return ranges


def _compile_queries(language: tree_sitter.Language, lang_dir: Path) -> None:
    """Compile every query file in lang_dir to catch invalid node/field names."""
    for scm_path in sorted(lang_dir.glob("*.scm")):
        tree_sitter.Query(language, scm_path.read_text(encoding="utf-8"))


def _parse_yaml(
    source: bytes,
    yaml_lang: tree_sitter.Language,
    included_ranges: list[tree_sitter.Range],
) -> tree_sitter.Tree:
    parser = tree_sitter.Parser(yaml_lang)
    parser.included_ranges = included_ranges
    tree = parser.parse(source)
    assert not tree.root_node.has_error, tree.root_node
    return tree


def _extract_injections(
    source: bytes,
    tree: tree_sitter.Tree,
    query: tree_sitter.Query,
) -> list[tuple[str, str]]:
    cursor = tree_sitter.QueryCursor(query)
    injections: list[tuple[str, str]] = []
    for pattern_index, captures in cursor.matches(tree.root_node):
        settings = query.pattern_settings(pattern_index)
        language = settings.get("injection.language")
        for node in captures.get("injection.content", []):
            text = source[node.start_byte : node.end_byte].decode("utf-8")
            injections.append((str(language), text))
    return injections


def _has_injection(
    injections: list[tuple[str, str]], lang: str, substring: str
) -> bool:
    return any(inj_lang == lang and substring in text for inj_lang, text in injections)


def check_yaml_queries() -> None:
    yaml_lang = tree_sitter.Language(tree_sitter_yaml.language())
    yaml_dir = ZED_DIR / "languages" / "docassemble_yaml"
    _compile_queries(yaml_lang, yaml_dir)

    injections_query = tree_sitter.Query(
        yaml_lang, (yaml_dir / "injections.scm").read_text(encoding="utf-8")
    )

    sample_bytes = (REPO_ROOT / "grammars/fixtures/sample.yml").read_bytes()
    sample_tree = _parse_yaml(
        sample_bytes, yaml_lang, _ranges_excluding_jinja(sample_bytes)
    )
    sample_injections = _extract_injections(sample_bytes, sample_tree, injections_query)

    assert _has_injection(sample_injections, "python", "def greet(name):"), (
        sample_injections
    )
    assert _has_injection(
        sample_injections, "python", "user_is_admin and not user_banned"
    ), sample_injections
    assert _has_injection(sample_injections, "python", "admin"), sample_injections
    assert _has_injection(sample_injections, "python", "user_logged_in"), (
        sample_injections
    )
    assert _has_injection(sample_injections, "javascript", "var total = 1 + 2;"), (
        sample_injections
    )
    assert _has_injection(
        sample_injections, "Docassemble Mako", "Hello ${ client_name }"
    ), sample_injections

    # Ensure code blocks are not double-injected as Mako.
    assert not _has_injection(sample_injections, "Docassemble Mako", "def greet"), (
        sample_injections
    )

    # Ensure plain YAML values do not trigger spurious injections.
    assert not any("Scope parity" in text for _, text in sample_injections), (
        sample_injections
    )
    assert not any("parity_reset" in text for _, text in sample_injections), (
        sample_injections
    )

    regions_bytes = (REPO_ROOT / "grammars/fixtures/regions.yml").read_bytes()
    regions_tree = _parse_yaml(
        regions_bytes, yaml_lang, _ranges_excluding_jinja(regions_bytes)
    )
    regions_injections = _extract_injections(
        regions_bytes, regions_tree, injections_query
    )
    assert _has_injection(regions_injections, "python", "total += 2"), (
        regions_injections
    )
    assert _has_injection(regions_injections, "python", "and user_allowed"), (
        regions_injections
    )
    assert _has_injection(regions_injections, "Docassemble Mako", "<%doc>"), (
        regions_injections
    )

    edge_tree = _parse_yaml(EDGE_YAML, yaml_lang, _ranges_excluding_jinja(EDGE_YAML))
    assert edge_tree.root_node.end_byte == len(EDGE_YAML), (
        edge_tree.root_node.end_byte,
        len(EDGE_YAML),
    )
    edge_injections = _extract_injections(EDGE_YAML, edge_tree, injections_query)
    assert _has_injection(edge_injections, "python", "validation_error"), (
        edge_injections
    )
    assert not _has_injection(
        edge_injections, "Docassemble Mako", "validation_error"
    ), edge_injections
    assert _has_injection(
        edge_injections, "python", "normalized = client_name.strip()"
    ), edge_injections
    assert _has_injection(
        edge_injections, "Docassemble Mako", "What is ${ user }'s name?"
    ), edge_injections
    assert _has_injection(edge_injections, "Docassemble Mako", "review_button("), (
        edge_injections
    )
    assert _has_injection(edge_injections, "javascript", 'val("show_name") == "yes"'), (
        edge_injections
    )

    print("PASS: Zed Docassemble YAML queries compile and match expected injections")


def _compile_local_grammar(
    cc: str, src_dir: Path, symbol: str, temp_dir: Path
) -> tree_sitter.Language:
    parser_c = src_dir / "parser.c"
    sources = [str(parser_c)]
    scanner_c = src_dir / "scanner.c"
    if scanner_c.exists():
        sources.append(str(scanner_c))
    out_lib = temp_dir / f"lib{symbol}.so"
    subprocess.run(
        [
            cc,
            "-shared",
            "-fPIC",
            "-O2",
            "-I",
            str(src_dir),
            *sources,
            "-o",
            str(out_lib),
        ],
        check=True,
    )
    lib = ctypes.CDLL(str(out_lib))
    fn = getattr(lib, symbol)
    fn.restype = ctypes.c_void_p
    pycapsule_new = ctypes.pythonapi.PyCapsule_New
    pycapsule_new.restype = ctypes.py_object
    pycapsule_new.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p]
    return tree_sitter.Language(pycapsule_new(fn(), b"tree_sitter.Language", None))


def check_local_jinja_and_mako_queries() -> None:
    """When Zed has fetched grammars locally, compile and test Jinja & Mako queries."""
    jinja_src = ZED_DIR / "grammars/jinja/tree-sitter-jinja/src"
    mako_src = ZED_DIR / "grammars/mako/src"
    has_jinja = (jinja_src / "parser.c").exists()
    has_mako = (mako_src / "parser.c").exists()
    if not has_jinja and not has_mako:
        print(
            "SKIP: local zed/grammars checkout not present; skipping Jinja/Mako query checks"
        )
        return

    cc = shutil.which("cc")
    if cc is None:
        print(
            "SKIP: C compiler (cc) not found on PATH; skipping local Jinja/Mako query checks"
        )
        return

    checked: list[str] = []
    with tempfile.TemporaryDirectory() as tmp:
        temp_dir = Path(tmp)

        if has_jinja:
            jinja_lang = _compile_local_grammar(
                cc, jinja_src, "tree_sitter_jinja", temp_dir
            )
            docassemble_dir = ZED_DIR / "languages/docassemble"
            _compile_queries(jinja_lang, docassemble_dir)

            injections_query = tree_sitter.Query(
                jinja_lang,
                (docassemble_dir / "injections.scm").read_text(encoding="utf-8"),
            )
            highlights_query = tree_sitter.Query(
                jinja_lang,
                (docassemble_dir / "highlights.scm").read_text(encoding="utf-8"),
            )
            jinja_tree = tree_sitter.Parser(jinja_lang).parse(EDGE_YAML)
            assert not jinja_tree.root_node.has_error, jinja_tree.root_node

            # Only `{# ... #}` should be highlighted as a Jinja comment; `## ...` must pass to YAML.
            jinja_comments = [
                EDGE_YAML[node.start_byte : node.end_byte].decode("utf-8")
                for _, captures in tree_sitter.QueryCursor(highlights_query).matches(
                    jinja_tree.root_node
                )
                for node in captures.get("comment", [])
            ]
            assert jinja_comments == ["{# real jinja comment #}"], jinja_comments

            # Combined Docassemble YAML injection must parse the whole file without errors.
            yaml_ranges: list[tree_sitter.Range] = []
            for pattern_index, captures in tree_sitter.QueryCursor(
                injections_query
            ).matches(jinja_tree.root_node):
                settings = injections_query.pattern_settings(pattern_index)
                assert settings.get("injection.language") == "Docassemble YAML", (
                    settings
                )
                assert "injection.combined" in settings, settings
                for node in captures.get("injection.content", []):
                    yaml_ranges.append(
                        tree_sitter.Range(
                            node.start_point,
                            node.end_point,
                            node.start_byte,
                            node.end_byte,
                        )
                    )
            yaml_ranges.sort(key=lambda r: r.start_byte)
            yaml_lang = tree_sitter.Language(tree_sitter_yaml.language())
            yaml_tree = _parse_yaml(EDGE_YAML, yaml_lang, yaml_ranges)
            assert yaml_tree.root_node.end_byte == len(EDGE_YAML), (
                yaml_tree.root_node.end_byte,
                len(EDGE_YAML),
            )
            checked.append("Jinja")
        else:
            print(
                f"SKIP: local Jinja grammar not found at {jinja_src}; skipping Jinja query checks"
            )

        if has_mako:
            mako_lang = _compile_local_grammar(
                cc, mako_src, "tree_sitter_mako", temp_dir
            )
            _compile_queries(mako_lang, ZED_DIR / "languages/docassemble_mako")
            checked.append("Mako")
        else:
            print(
                f"SKIP: local Mako grammar not found at {mako_src}; skipping Mako query checks"
            )

    if "Jinja" in checked:
        print(
            f"PASS: Zed local {' and '.join(checked)} queries compile and pass combined injection checks"
        )
    else:
        print("PASS: Zed local Mako queries compile")


def check_detection_corpus_schema() -> None:
    cases = json.loads(
        (REPO_ROOT / "fixtures/detection/paths.json").read_text(encoding="utf-8")
    )
    assert cases, "detection corpus must not be empty"
    for case in cases:
        assert isinstance(case.get("zed"), bool), case
        # Zed's recommended file_types globs match both .yml and .yaml under
        # data/questions/, matching Kakoune's policy.
        assert case["zed"] == case["kakoune"], case
    print("PASS: Shared detection corpus includes expected Zed outcomes")


def check_rust_and_wasm() -> None:
    cargo = shutil.which("cargo")
    if cargo is None:
        print("SKIP: cargo not found on PATH; skipping Rust tests and Wasm build")
        return

    subprocess.run([cargo, "fmt", "--check"], cwd=ZED_DIR, check=True)
    subprocess.run([cargo, "test"], cwd=ZED_DIR, check=True)
    subprocess.run(
        [cargo, "clippy", "--all-targets", "--", "-D", "warnings"],
        cwd=ZED_DIR,
        check=True,
    )

    rustup = shutil.which("rustup")
    if rustup is not None:
        targets = subprocess.run(
            [rustup, "target", "list", "--installed"],
            cwd=ZED_DIR,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.splitlines()
        if "wasm32-wasip2" not in targets:
            print(
                "SKIP: rustup target wasm32-wasip2 not installed; "
                "run `rustup target add wasm32-wasip2` to build the Zed Wasm extension"
            )
            return

    subprocess.run(
        [cargo, "build", "--target", "wasm32-wasip2"],
        cwd=ZED_DIR,
        check=True,
    )
    print("PASS: Zed Rust unit tests, clippy, and wasm32-wasip2 build succeeded")


def main() -> None:
    check_manifest_and_configs()
    check_yaml_queries()
    check_local_jinja_and_mako_queries()
    check_detection_corpus_schema()
    check_rust_and_wasm()


if __name__ == "__main__":
    main()
