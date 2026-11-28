; Docassemble YAML language injections for Zed.
; Mirrors the shared TextMate grammars in grammars/textmate/:
; - Embedded Python: code / <modifier> code / validation code, if, need,
;   show if / hide if / enable if / disable if, and on change block scalars.
; - Embedded JavaScript: script and js show/hide/enable/disable if.
; - Embedded Mako & Jinja: template regions in non-code block scalars, flow
;   scalars, sequence items, and mapping keys (such as field labels).

((comment) @injection.content
  (#set! injection.language "comment"))

; --- Python: block scalars ---------------------------------------------------

(block_mapping_pair
  key: (flow_node
    (plain_scalar
      (string_scalar) @_key))
  value: (block_node
    (block_scalar) @injection.content)
  (#match? @_key "^(([A-Za-z]+ )?code|show if|hide if|enable if|disable if|if|need)$")
  (#set! injection.language "python"))

(block_mapping_pair
  key: (flow_node
    (plain_scalar
      (string_scalar) @_parent_key))
  value: (block_node
    (block_mapping
      (block_mapping_pair
        value: (block_node
          (block_scalar) @injection.content))))
  (#eq? @_parent_key "on change")
  (#set! injection.language "python"))

; --- Python: inline expressions and condition lists --------------------------

(block_mapping_pair
  key: (flow_node
    (plain_scalar
      (string_scalar) @_key))
  value: (flow_node
    (plain_scalar
      (string_scalar) @injection.content))
  (#match? @_key "^(if|need|show if|hide if|enable if|disable if)$")
  (#set! injection.language "python"))

(block_mapping_pair
  key: (flow_node
    (plain_scalar
      (string_scalar) @_key))
  value: (block_node
    (block_sequence
      (block_sequence_item
        (flow_node
          (plain_scalar
            (string_scalar) @injection.content)))))
  (#match? @_key "^(if|need)$")
  (#set! injection.language "python"))

; --- JavaScript: script blocks and JS condition modifiers --------------------

(block_mapping_pair
  key: (flow_node
    (plain_scalar
      (string_scalar) @_key))
  value: (block_node
    (block_scalar) @injection.content)
  (#match? @_key "^(script|js show if|js hide if|js enable if|js disable if)$")
  (#set! injection.language "javascript"))

(block_mapping_pair
  key: (flow_node
    (plain_scalar
      (string_scalar) @_key))
  value: (flow_node
    (plain_scalar
      (string_scalar) @injection.content))
  (#match? @_key "^(js show if|js hide if|js enable if|js disable if)$")
  (#set! injection.language "javascript"))

; --- Mako (with nested Python & Jinja) in non-code text regions --------------

(block_mapping_pair
  key: (flow_node
    (plain_scalar
      (string_scalar) @_key))
  value: (block_node
    (block_scalar) @injection.content)
  (#not-match? @_key "^(([A-Za-z]+ )?code|show if|hide if|enable if|disable if|if|need|script|js show if|js hide if|js enable if|js disable if)$")
  (#match? @injection.content "(\\$\\{|<%|(^|\n)[ \t]*%[ \t]*(if|elif|else|endif|for|endfor)\\b)")
  (#set! injection.language "Docassemble Mako"))

(block_mapping_pair
  key: (flow_node
    (plain_scalar
      (string_scalar) @_key))
  value: (flow_node
    [
      (plain_scalar
        (string_scalar) @injection.content)
      (double_quote_scalar) @injection.content
      (single_quote_scalar) @injection.content
    ])
  (#not-match? @_key "^(([A-Za-z]+ )?code|show if|hide if|enable if|disable if|if|need|script|js show if|js hide if|js enable if|js disable if)$")
  (#match? @injection.content "(\\$\\{|<%)")
  (#set! injection.language "Docassemble Mako"))

(block_mapping_pair
  key: (flow_node
    [
      (plain_scalar
        (string_scalar) @injection.content)
      (double_quote_scalar) @injection.content
      (single_quote_scalar) @injection.content
    ])
  (#match? @injection.content "(\\$\\{|<%)")
  (#set! injection.language "Docassemble Mako"))

(block_sequence_item
  (flow_node
    [
      (plain_scalar
        (string_scalar) @injection.content)
      (double_quote_scalar) @injection.content
      (single_quote_scalar) @injection.content
    ])
  (#match? @injection.content "(\\$\\{|<%)")
  (#set! injection.language "Docassemble Mako"))

; --- Pure Jinja in non-code text regions (when no Mako syntax is present) ----

(block_mapping_pair
  key: (flow_node
    (plain_scalar
      (string_scalar) @_key))
  value: (block_node
    (block_scalar) @injection.content)
  (#not-match? @_key "^(([A-Za-z]+ )?code|show if|hide if|enable if|disable if|if|need|script|js show if|js hide if|js enable if|js disable if)$")
  (#match? @injection.content "[{][{%#]")
  (#not-match? @injection.content "(\\$\\{|<%|(^|\n)[ \t]*%[ \t]*(if|elif|else|endif|for|endfor)\\b)")
  (#set! injection.language "Docassemble Jinja"))

(block_mapping_pair
  key: (flow_node
    (plain_scalar
      (string_scalar) @_key))
  value: (flow_node
    [
      (plain_scalar
        (string_scalar) @injection.content)
      (double_quote_scalar) @injection.content
      (single_quote_scalar) @injection.content
    ])
  (#not-match? @_key "^(([A-Za-z]+ )?code|show if|hide if|enable if|disable if|if|need|script|js show if|js hide if|js enable if|js disable if)$")
  (#match? @injection.content "[{][{%#]")
  (#not-match? @injection.content "(\\$\\{|<%)")
  (#set! injection.language "Docassemble Jinja"))

(block_mapping_pair
  key: (flow_node
    [
      (plain_scalar
        (string_scalar) @injection.content)
      (double_quote_scalar) @injection.content
      (single_quote_scalar) @injection.content
    ])
  (#match? @injection.content "[{][{%#]")
  (#not-match? @injection.content "(\\$\\{|<%)")
  (#set! injection.language "Docassemble Jinja"))

(block_sequence_item
  (flow_node
    [
      (plain_scalar
        (string_scalar) @injection.content)
      (double_quote_scalar) @injection.content
      (single_quote_scalar) @injection.content
    ])
  (#match? @injection.content "[{][{%#]")
  (#not-match? @injection.content "(\\$\\{|<%)")
  (#set! injection.language "Docassemble Jinja"))
