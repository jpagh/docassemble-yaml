; Nested language injections inside Docassemble Mako regions.
; Jinja directives are handled by the outer Docassemble (Jinja) layer, so only
; Mako's Python expressions/lines/blocks and doc comments are injected here.

((injected_python_expression) @injection.content
  (#set! injection.language "python"))

((injected_python_line) @injection.content
  (#set! injection.language "python"))

((injected_python_block) @injection.content
  (#set! injection.language "python"))

((doc) @injection.content
  (#set! injection.language "comment"))
