; Outer Docassemble Jinja syntax highlighting for Zed (cathaysia/tree-sitter-jinja).
; Non-Jinja text (`content`, `inline`, and `## ...` line comments) is left
; uncaptured so the combined `Docassemble YAML` injection highlights YAML,
; Markdown headings, comments, Python, JavaScript, and Mako cleanly.

[
  "{{"
  "{{-"
  "{{+"
  "+}}"
  "-}}"
  "}}"
  "{%"
  "{%-"
  "{%+"
  "+%}"
  "-%}"
  "%}"
] @punctuation.special

((comment) @comment
  (#match? @comment "^\\s*\\{#"))

(string_literal) @string

(number_literal) @number
(float_literal) @number

(boolean_literal) @boolean
(null_literal) @constant.builtin

(identifier) @variable

(expression
  "."
  (expression)+ @property)

(assignment_expression
  "."
  (identifier)+ @property)

(function_call
  (identifier) @function)

[
  "if"
  "elif"
  "else"
  "endif"
  "for"
  "in"
  "endfor"
  "continue"
  "break"
  "block"
  "endblock"
  "macro"
  "endmacro"
  "call"
  "endcall"
  "filter"
  "endfilter"
  "set"
  "endset"
  "with"
  "endwith"
  "trans"
  "endtrans"
  "pluralize"
  "autoescape"
  "endautoescape"
  "do"
  "debug"
  "required"
  "include"
  "import"
  "from"
  "extends"
  "as"
] @keyword

(binary_expression
  (binary_operator) @_op
  (unary_expression
    (primary_expression
      (identifier) @function))
  (#eq? @_op "|"))

(binary_operator) @operator
[
  "not"
  "!"
] @operator

(builtin_test
  [
    "boolean"
    "callable"
    "defined"
    "divisibleby"
    "eq"
    "escaped"
    "even"
    "filter"
    "float"
    "ge"
    "gt"
    "in"
    "integer"
    "iterable"
    "le"
    "lower"
    "lt"
    "mapping"
    "ne"
    "none"
    "number"
    "odd"
    "sameas"
    "sequence"
    "string"
    "test"
    "undefined"
    "upper"
  ] @keyword)

[
  (attribute_ignore)
  (attribute_context)
  "recursive"
] @attribute

[
  ","
  "."
  ":"
] @punctuation.delimiter

[
  "("
  ")"
  "["
  "]"
] @punctuation.bracket

(raw_body) @text.literal

(inline_trans
  "_" @function)
