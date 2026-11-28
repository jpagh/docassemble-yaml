; Nested language injections inside Docassemble Mako regions.
; Text chunks outside Mako tags are combined and passed to Docassemble Jinja
; so mixed Mako + Jinja text blocks highlight both template syntaxes cleanly.

((injected_python_expression) @injection.content
  (#set! injection.language "python"))

((injected_python_line) @injection.content
  (#set! injection.language "python"))

((injected_python_block) @injection.content
  (#set! injection.language "python"))

((doc) @injection.content
  (#set! injection.language "comment"))

((injected_html) @injection.content
  (#set! injection.language "Docassemble Jinja")
  (#set! injection.combined))
