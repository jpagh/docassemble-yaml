"""Validate the Zed extension manifest, queries, detection cases, and Wasm build."""

from __future__ import annotations

import json
import shutil
import subprocess
import tomllib
from pathlib import Path

import tree_sitter
import tree_sitter_yaml

ZED_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = ZED_DIR.parent

EXPECTED_LANGUAGES = {
    "docassemble": {
        "name": "Docassemble",
        "grammar": "yaml",
        "hidden": False,
        "path_suffixes": ["dyml"],
    },
    "docassemble_mako": {
        "name": "Docassemble Mako",
        "grammar": "mako",
        "hidden": True,
        "path_suffixes": [],
    },
    "docassemble_jinja": {
        "name": "Docassemble Jinja",
        "grammar": "jinja",
        "hidden": True,
        "path_suffixes": [],
    },
}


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


def _extract_injections(
    source: bytes,
    yaml_lang: tree_sitter.Language,
    query: tree_sitter.Query,
) -> list[tuple[str, str]]:
    parser = tree_sitter.Parser(yaml_lang)
    tree = parser.parse(source)
    cursor = tree_sitter.QueryCursor(query)
    injections: list[tuple[str, str]] = []
    for pattern_index, captures in cursor.matches(tree.root_node):
        settings = query.pattern_settings(pattern_index)
        language = settings.get("injection.language")
        for node in captures.get("injection.content", []):
            text = source[node.start_byte : node.end_byte].decode("utf-8")
            injections.append((str(language), text))
    return injections


def check_yaml_queries() -> None:
    yaml_lang = tree_sitter.Language(tree_sitter_yaml.language())
    docassemble_dir = ZED_DIR / "languages" / "docassemble"

    for scm_path in sorted(docassemble_dir.glob("*.scm")):
        # Compiles every query against tree-sitter-yaml to catch invalid node/field names.
        tree_sitter.Query(yaml_lang, scm_path.read_text(encoding="utf-8"))

    injections_query = tree_sitter.Query(
        yaml_lang, (docassemble_dir / "injections.scm").read_text(encoding="utf-8")
    )

    sample_bytes = (REPO_ROOT / "grammars/fixtures/sample.yml").read_bytes()
    sample_injections = _extract_injections(sample_bytes, yaml_lang, injections_query)

    def has_injection(lang: str, substring: str) -> bool:
        return any(
            inj_lang == lang and substring in text
            for inj_lang, text in sample_injections
        )

    assert has_injection("python", "def greet(name):"), sample_injections
    assert has_injection("python", "user_is_admin and not user_banned"), (
        sample_injections
    )
    assert has_injection("python", "admin"), sample_injections
    assert has_injection("python", "user_logged_in"), sample_injections
    assert has_injection("javascript", "var total = 1 + 2;"), sample_injections
    assert has_injection("Docassemble Mako", "Hello ${ client_name }"), (
        sample_injections
    )

    # Ensure code blocks are not double-injected as Mako or Jinja.
    assert not any(
        lang in {"Docassemble Mako", "Docassemble Jinja"} and "def greet" in text
        for lang, text in sample_injections
    ), sample_injections

    # Ensure plain YAML values do not trigger spurious injections.
    assert not any("Scope parity" in text for _, text in sample_injections), (
        sample_injections
    )
    assert not any("parity_reset" in text for _, text in sample_injections), (
        sample_injections
    )

    regions_bytes = (REPO_ROOT / "grammars/fixtures/regions.yml").read_bytes()
    regions_injections = _extract_injections(regions_bytes, yaml_lang, injections_query)
    assert any(
        lang == "python" and "total += 2" in text for lang, text in regions_injections
    ), regions_injections
    assert any(
        lang == "python" and "and user_allowed" in text
        for lang, text in regions_injections
    ), regions_injections
    assert any(
        lang == "Docassemble Mako" and "<%doc>" in text
        for lang, text in regions_injections
    ), regions_injections

    # Targeted edge cases: validation code, on change block, js show if,
    # Mako in field label key, pure Jinja block, and code containing ${...}.
    edge_yaml = b"""---
validation code: |
  if x == "${not_mako}":
    validation_error("bad")
---
on change:
  client_name: |
    normalized = client_name.strip()
---
question: Welcome
fields:
  - What is ${ user }'s name?: user_name
    js show if: val("show_name") == "yes"
---
subquestion: |
  Hello {{ client_name }}
  {% if ready %}Ready{% endif %}
"""
    edge_injections = _extract_injections(edge_yaml, yaml_lang, injections_query)
    assert any(
        lang == "python" and "validation_error" in text
        for lang, text in edge_injections
    ), edge_injections
    assert not any(
        lang in {"Docassemble Mako", "Docassemble Jinja"} and "validation_error" in text
        for lang, text in edge_injections
    ), edge_injections
    assert any(
        lang == "python" and "normalized = client_name.strip()" in text
        for lang, text in edge_injections
    ), edge_injections
    assert any(
        lang == "Docassemble Mako" and "What is ${ user }'s name?" in text
        for lang, text in edge_injections
    ), edge_injections
    assert any(
        lang == "javascript" and 'val("show_name") == "yes"' in text
        for lang, text in edge_injections
    ), edge_injections
    assert any(
        lang == "Docassemble Jinja" and "Hello {{ client_name }}" in text
        for lang, text in edge_injections
    ), edge_injections

    print("PASS: Zed Docassemble YAML queries compile and match expected injections")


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
    check_detection_corpus_schema()
    check_rust_and_wasm()


if __name__ == "__main__":
    main()
