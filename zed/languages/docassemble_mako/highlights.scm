; Docassemble Mako highlighting for Zed (sbaldasty/tree-sitter-mako).
; Plain text outside template tags (`injected_html`) is intentionally left
; uncaptured so the host Docassemble YAML highlight (@string or @property)
; remains visible and nested Jinja injections can highlight {{ ... }} / {% ... %}.

(comment) @comment
(doc) @comment

(identifier) @variable
(qualified_identifier) @property @variable

(string) @string

[
  "<%"
  "%>"
  "<%!"
  "<%include"
  "<%inherit"
  "<%namespace"
  "<%text"
  "<%doc"
  "<%page"
  "<%block"
  "<%def"
  "<%call"
  "</%include>"
  "</%inherit>"
  "</%namespace>"
  "</%text>"
  "</%doc>"
  "</%page>"
  "</%block>"
  "</%def>"
  "</%call>"
  "/>"
] @keyword

">" @punctuation.bracket

[
  "endif"
  "endfor"
] @keyword

[
  "${"
  "}"
] @punctuation.special

(user_tag
  (identifier) @tag
  ":" @punctuation.delimiter
  (identifier) @tag)

(user_block
  "</%" @keyword
  (user_tag
    (identifier) @tag
    ":" @punctuation.delimiter
    (identifier) @tag)
  ">" @punctuation.bracket)

(attribute
  (identifier) @attribute
  "=" @operator)

(newline_filter) @punctuation.special
(escaped_line_percent) @string.escape

(python_expression_filter
  (qualified_identifier) @function)

[
  "="
  ","
  "|"
  "."
  ":"
] @punctuation.delimiter

(text) @text.literal
