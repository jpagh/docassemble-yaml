; Outer Docassemble (Jinja) -> combined Docassemble YAML injection for Zed.
; Docassemble `# use jinja` files preprocess Jinja directives before YAML
; parsing, so top-level `{% macro ... %}`, `{% if ... %}`, `{{ ... }}`, and
; `{# ... #}` must be excluded from `tree-sitter-yaml`'s `included_ranges`.
;
; `cathaysia/tree-sitter-jinja` also matches `## ...` as `(comment)` and
; `# if ...` / `# for ...` etc. as `(inline)`. Docassemble does not enable
; Jinja line statements or `##` line comments (and `##` is used for YAML
; comments, Markdown headings, and Mako comments), so those spans are passed
; through to `Docassemble YAML` in the same combined pattern.

([
  (content)
  (inline)
  (comment)
] @injection.content
  (#not-match? @injection.content "^\\s*\\{#")
  (#set! injection.language "Docassemble YAML")
  (#set! injection.combined))
