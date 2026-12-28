# Docassemble support for Zed

A [Zed](https://zed.dev) extension providing Tree-sitter syntax highlighting
(YAML with embedded Python, JavaScript, Mako, and Jinja) and `docassemble-lsp`
integration for [Docassemble](https://docassemble.org) interview YAML files.

## What's included

- **Syntax highlighting** via Tree-sitter (`cathaysia/tree-sitter-jinja` outer
  layer injecting a combined `zed-industries/tree-sitter-yaml` layer, plus
  `sbaldasty/tree-sitter-mako` and Zed's built-in Python and JavaScript
  grammars):
  - **Outer Jinja** (`{{ ... }}`, `{% ... %}`, `{# ... #}`), including
    top-level `# use jinja` macros (`{% macro ... %}` / `{%- endmacro %}`),
    standalone `{{ ... }}` macro calls, and mixed Mako + Jinja text blocks
  - **Embedded Python** in `code:` / `<modifier> code:` / `validation code:`,
    `if:`, `need:`, `show if:` / `hide if:` / `enable if:` / `disable if:`,
    and `on change:` block scalars
  - **Embedded JavaScript** in `script:` and `js show if:` / `js hide if:` /
    `js enable if:` / `js disable if:`
  - **Embedded Mako** (`${ ... }`, `<% ... %>`, `<%doc>...</%doc>`, `% if ...:`)
    with Python highlighting inside Mako expressions/blocks
  - Bracket matching, outline, comments, redactions, and Vim text objects
- **Language server (`docassemble-lsp`)**: diagnostics, completions, hover,
  go-to-definition, find references, document/workspace symbols, document links,
  code actions, and formatting

## Install

### 1. Install `docassemble-lsp`

Make sure `docassemble-lsp` is on your `PATH`:

```bash
uv tool install docassemble-lsp
# or: pipx install docassemble-lsp
```

### 2. Install the Zed extension (dev extension)

1. Ensure the Rust `wasm32-wasip2` target is installed via `rustup`:

   ```bash
   rustup target add wasm32-wasip2
   ```

2. Open Zed and run **`zed: extensions`** from the Command Palette
   (`Cmd+Shift+P` / `Ctrl+Shift+P`).
3. Click **Install Dev Extension** and select the `zed/` directory in this
   repository.

### 3. Associate Docassemble interview files (`file_types`)

Docassemble interviews use `.yml`/`.yaml`, and Zed extension manifests cannot
declare directory globs in `path_suffixes` without hijacking every YAML file in
the editor (the same constraint used by Zed's Ansible and GitHub Actions
extensions). By default, the extension only claims `.dyml` automatically.

Add `file_types` to your Zed user settings (`~/.config/zed/settings.json`) or a
project-local `.zed/settings.json` to automatically activate Docassemble for
interviews under `data/questions/`:

```jsonc
{
  "file_types": {
    "Docassemble": [
      "**/data/questions/**/*.yml",
      "**/data/questions/**/*.yaml"
    ]
  }
}
```

For interviews kept outside `data/questions/`, either add extra globs to
`file_types` or pick **Docassemble** from Zed's language selector in the status
bar (or add a modeline comment like `# vim: ft=docassemble`).

## Configuring `docassemble-lsp`

By default, the extension resolves `docassemble-lsp` from your shell `PATH` and
launches `docassemble-lsp lsp`.

To point Zed at a specific virtualenv, custom flags, or a local monorepo
checkout, configure `lsp.docassemble-lsp` in `~/.config/zed/settings.json` or
`.zed/settings.json`:

```jsonc
{
  "lsp": {
    "docassemble-lsp": {
      "binary": {
        "path": "mise",
        "arguments": [
          "run",
          "--cd",
          "/path/to/docassemble-yaml",
          "//lsp:lsp"
        ],
        "env": {
          "DOCASSEMBLE_LSP_LOG_LEVEL": "INFO"
        }
      }
    }
  }
}
```

To use a project virtualenv directly:

```jsonc
{
  "lsp": {
    "docassemble-lsp": {
      "binary": {
        "path": "/path/to/project/.venv/bin/docassemble-lsp",
        "arguments": ["lsp"]
      }
    }
  }
}
```

To enable formatting with `docassemble-lsp` on save for Docassemble files:

```jsonc
{
  "languages": {
    "Docassemble": {
      "format_on_save": "on",
      "formatter": "language_server"
    }
  }
}
```

Project-level diagnostic settings (`conventions`, `ignore-codes`, etc.) are
still read per document by `docassemble-lsp` from `pyproject.toml` or
`docassemble-lsp.toml` — see [`lsp/README.md`](../lsp/README.md).

## Development & verification

Run the extension checks from the monorepo root:

```bash
mise run //zed:check
```

This checks:

- TOML formatting and linting (`tombi`)
- `extension.toml` and `languages/*/config.toml` schema/cross-references (and
  ensures `.yml`/`.yaml` are never globally claimed)
- Tree-sitter query compilation and injection assertions against
  `grammars/fixtures/sample.yml`, `grammars/fixtures/regions.yml`, and edge
  cases
- Local Jinja and Mako Tree-sitter query compilation and combined injection
  checks when `zed/grammars/` checkouts and a C compiler (`cc`) are available
  (skipped loudly otherwise)
- Shared detection corpus (`fixtures/detection/paths.json`) via Rust's
  `globset` crate
- `cargo fmt --check`, `cargo test`, `cargo clippy`, and
  `cargo build --target wasm32-wasip2` (skipped loudly if `cargo` or
  `wasm32-wasip2` is not installed)

To rebuild the dev extension Wasm artifact (`zed/extension.wasm`) after
changing the extension:

```bash
mise run //zed:rebuild
```

This installs the `wasm32-wasip2` rustup target if it is missing, builds in
release mode and copies the result to `extension.wasm`, which Zed's dev
extension loads after a window reload or reconnect. It does not rebuild the
Tree-sitter grammars or refresh Zed's cached language list in
`extensions/index.json`; use **Rebuild** from `zed: extensions` when grammar
revisions in `extension.toml` or directories under `languages/` change.

### Troubleshooting

- **Extension logs**: run `zed: open log` from the Command Palette or launch
  `zed --foreground` from a terminal to inspect grammar compilation and LSP
  startup errors.
- **`docassemble-lsp` not found**: install `docassemble-lsp` onto your shell
  `PATH` (`uv tool install docassemble-lsp`) or set
  `lsp.docassemble-lsp.binary.path` in Zed settings.
- **File opens as plain YAML**: check your `file_types` globs in
  `settings.json`, close and reopen the tab, or switch the buffer language to
  **Docassemble** from the status bar.
