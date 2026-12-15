# Docassemble support for ttt

Grammar-only [ttt](https://tttedit.dev) plugin for Docassemble interview YAML:
YAML highlighting with embedded Python (`code:`, `validation code:`,
`if:`, `need:`, `show if:` and friends, `on change:`), JavaScript (`script:`
and `js show if:` and friends), Mako (`${...}`, `<%...%>`, `% ...`), and Jinja
(`{{...}}`, `{%...%}`, `{#...#}`). `docassemble-lsp` is configured separately
in ttt's `lsp.servers` (see [Language server](#language-server)).

- `plugin.ttt.json` — grammar-only plugin manifest.
- `syntaxes/docassemble.tmLanguage.json`, `syntaxes/mako.tmLanguage.json`,
  `syntaxes/jinja.tmLanguage.json` — generated packaging copies of the shared
  sources in [`grammars/textmate/`](../grammars/textmate).
- `scripts/build_grammar.py` — generator; run after editing shared grammars:

  ```sh
  mise run //ttt:grammar:sync
  ```

- `scripts/check_highlighting.py` — optional real-ttt smoke check
  (`mise run //ttt:check` skips loudly when ttt is not installed).

## Install

### As a ttt grammar plugin

Copy the plugin directory into ttt's plugin directory under its manifest name:

```sh
mkdir -p "$HOME/.config/ttt/plugins"
cp -R ttt "$HOME/.config/ttt/plugins/ttt-lang-docassemble"
```

Start ttt (or reload plugins) and approve **Docassemble YAML**. ttt copies the
grammar files into `~/.config/ttt/grammars/ttt-lang-docassemble/`, adds their
entries to `editor.grammars`, and switches open YAML files immediately.

### With chezmoi / manual config

Copy `syntaxes/*.tmLanguage.json` to `~/.config/ttt/grammars/docassemble/` and
add the entries to `~/.config/ttt/settings.json`:

```json
{
  "editor": {
    "grammars": [
      {
        "path": "grammars/docassemble/docassemble.tmLanguage.json",
        "language": "Docassemble",
        "fileTypes": ["yml", "yaml"]
      },
      {
        "path": "grammars/docassemble/mako.tmLanguage.json",
        "language": "mako"
      },
      {
        "path": "grammars/docassemble/jinja.tmLanguage.json",
        "language": "jinja"
      }
    ]
  }
}
```

`mako` and `jinja` are external dependencies of the Docassemble grammar and
must stay listed alongside it. Paths are relative to `~/.config/ttt/` unless
absolute.

ttt does not watch `settings.json`; run **Ctrl+P → Reload Settings** or restart
ttt after changing the file, and use **Ctrl+P → LSP: Server Restart** if the LSP
server had previously failed.

## YAML claim and detection

ttt grammar entries match by file extension or exact filename, not by directory
glob, so the Docassemble grammar claims `.yml` and `.yaml` globally. Ordinary
YAML files still highlight as YAML, but their language name shows as
`Docassemble`; ttt has no path-based detection like the Fresh/Kakoune packs
(`data/questions/`). To restrict automatic matching, change the root entry's
`fileTypes` to `["dyml"]` and use `.dyml` for interviews, or use ttt's language
picker per file.

## Language server

Install `docassemble-lsp` (for example `uv tool install docassemble-lsp`, or
your project's virtualenv) and add the server to `lsp.servers`:

```json
{
  "lsp": {
    "servers": {
      "docassemble": {
        "command": ["docassemble-lsp", "lsp"],
        "languages": { ".yml": "docassemble", ".yaml": "docassemble" },
        "rootMarkers": ["pyproject.toml", "docassemble", ".git"]
      }
    }
  }
}
```

If ttt is launched from a GUI/launcher rather than a shell, use the absolute
path to `docassemble-lsp` (mise shims are not on the launch PATH).

## Verification

Run from the repository root:

```sh
mise run //ttt:check
```

This checks formatting and linting, that the committed grammar files are
byte-for-byte current with the generator, the plugin manifest paths, and — when
ttt is installed — that ttt loads the `Docassemble` grammar in a throwaway
config directory without reporting grammar errors.
