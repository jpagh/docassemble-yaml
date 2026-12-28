; Docassemble YAML syntax highlighting for Zed.
; Based on Zed's built-in YAML queries for zed-industries/tree-sitter-yaml.

(boolean_scalar) @boolean

(null_scalar) @constant.builtin

; Only explicitly quoted scalars get @string; unquoted plain scalars and
; block scalar bodies stay default foreground text to match VS Code's
; Docassemble TextMate grammar (where plain/block text is unstyled unless
; highlighted by embedded Python, JavaScript, Mako, or Jinja).
[
  (double_quote_scalar)
  (single_quote_scalar)
] @string

(escape_sequence) @string.escape

[
  (integer_scalar)
  (float_scalar)
] @number

(comment) @comment

[
  (anchor_name)
  (alias_name)
  (tag)
] @type

key: (flow_node
  [
    (plain_scalar
      (string_scalar))
    (double_quote_scalar)
    (single_quote_scalar)
  ] @property)

[
  ","
  "-"
  ":"
  ">"
  "?"
  "|"
] @punctuation.delimiter

[
  "["
  "]"
  "{"
  "}"
] @punctuation.bracket

[
  "*"
  "&"
  "---"
  "..."
] @punctuation.special
