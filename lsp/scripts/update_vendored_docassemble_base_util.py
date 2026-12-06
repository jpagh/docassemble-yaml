from __future__ import annotations

import ast
import importlib.util
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

TARGETS = {
    "docassemble.base.util": REPO_ROOT
    / "src"
    / "docassemble_lsp"
    / "data"
    / "vendored_docassemble_base_util.pyi",
    "docassemble.base.functions": REPO_ROOT
    / "src"
    / "docassemble_lsp"
    / "data"
    / "vendored_docassemble_base_functions.pyi",
    "docassemble.base.error": REPO_ROOT
    / "src"
    / "docassemble_lsp"
    / "data"
    / "vendored_docassemble_base_error.pyi",
}


def _load_core_definitions():
    source_root = str(REPO_ROOT / "src")
    if source_root not in sys.path:
        sys.path.insert(0, source_root)

    from docassemble_lsp.core import python_modules as core_modules

    return core_modules


def _load_tree(module_name: str) -> tuple[Path, ast.Module]:
    spec = importlib.util.find_spec(module_name)
    if spec is None or spec.origin in {None, "built-in", "frozen"}:
        raise SystemExit(f"Could not resolve {module_name}")

    origin = spec.origin
    if origin is None:
        raise SystemExit(f"Could not resolve {module_name}")

    source_path = Path(origin)
    source = source_path.read_text(encoding="utf-8")
    return source_path, ast.parse(source)


def _annotation_text(annotation: ast.expr | None, *, default: str = "Any") -> str:
    if annotation is None:
        return default
    return ast.unparse(annotation)


def _render_arg(
    argument: ast.arg, *, defaulted: bool, allow_untyped_self: bool = False
) -> str:
    if (
        allow_untyped_self
        and argument.arg in {"self", "cls"}
        and argument.annotation is None
    ):
        rendered = argument.arg
    else:
        rendered = f"{argument.arg}: {_annotation_text(argument.annotation)}"
    if defaulted:
        rendered += " = ..."
    return rendered


def _render_arguments(arguments: ast.arguments, *, is_method: bool) -> str:
    parts: list[str] = []
    positional = [*arguments.posonlyargs, *arguments.args]
    positional_defaults = [False] * (len(positional) - len(arguments.defaults)) + [
        True
    ] * len(arguments.defaults)

    for index, argument in enumerate(arguments.posonlyargs):
        parts.append(
            _render_arg(
                argument,
                defaulted=positional_defaults[index],
                allow_untyped_self=is_method,
            )
        )
    if arguments.posonlyargs:
        parts.append("/")

    offset = len(arguments.posonlyargs)
    for index, argument in enumerate(arguments.args):
        parts.append(
            _render_arg(
                argument,
                defaulted=positional_defaults[offset + index],
                allow_untyped_self=is_method,
            )
        )

    if arguments.vararg is not None:
        parts.append(
            f"*{arguments.vararg.arg}: {_annotation_text(arguments.vararg.annotation)}"
        )
    elif arguments.kwonlyargs:
        parts.append("*")

    for argument, default in zip(arguments.kwonlyargs, arguments.kw_defaults):
        parts.append(
            _render_arg(
                argument,
                defaulted=default is not None,
                allow_untyped_self=False,
            )
        )

    if arguments.kwarg is not None:
        parts.append(
            f"**{arguments.kwarg.arg}: {_annotation_text(arguments.kwarg.annotation)}"
        )

    return ", ".join(parts)


def _unwrap_method_wrapper(expr: ast.expr | None) -> tuple[str | None, str | None]:
    """Return ``(method_name, wrapper_decorator)`` for ``name`` or ``classmethod(name)``."""
    wrapper_names = _load_core_definitions()._METHOD_WRAPPER_NAMES
    if expr is None:
        return (None, None)
    if isinstance(expr, ast.Name):
        return (expr.id, None)
    if (
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Name)
        and expr.func.id in wrapper_names
        and expr.args
    ):
        inner_name, _ = _unwrap_method_wrapper(expr.args[0])
        if inner_name is None:
            return (None, None)
        return (inner_name, expr.func.id)
    return (None, None)


def _render_decorators(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    *,
    extra_decorators: tuple[str, ...] = (),
) -> list[str]:
    supported = _load_core_definitions()._METHOD_WRAPPER_NAMES
    if extra_decorators:
        return [
            f"@{extra}"
            for extra in dict.fromkeys(extra_decorators)
            if extra in supported
        ]
    lines: list[str] = []
    seen: set[str] = set()
    for decorator in node.decorator_list:
        text = ast.unparse(decorator)
        if text in supported and text not in seen:
            lines.append(f"@{text}")
            seen.add(text)
    return lines


def _render_function(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    *,
    indent: str = "",
    is_method: bool = False,
    name_override: str | None = None,
    extra_decorators: tuple[str, ...] = (),
) -> list[str]:
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    arguments = _render_arguments(node.args, is_method=is_method)
    returns = _annotation_text(node.returns)
    name = name_override or node.name
    lines = [
        f"{indent}{decorator}"
        for decorator in _render_decorators(node, extra_decorators=extra_decorators)
    ]
    lines.append(f"{indent}{prefix} {name}({arguments}) -> {returns}:")
    docstring = ast.get_docstring(node)
    if docstring:
        body_indent = f"{indent}    "
        if "\n" in docstring:
            lines.append(f'{body_indent}"""')
            for doc_line in docstring.splitlines():
                lines.append(f"{body_indent}{doc_line}")
            lines.append(f'{body_indent}"""')
        else:
            lines.append(f'{body_indent}"""{docstring}"""')
    lines.append(f"{indent}    ...")
    return lines


def _render_class(node: ast.ClassDef, *, name_override: str | None = None) -> list[str]:
    bases = [ast.unparse(base) for base in node.bases]
    bases.extend(
        f"{keyword.arg}={ast.unparse(keyword.value)}"
        for keyword in node.keywords
        if keyword.arg
    )
    suffix = f"({', '.join(bases)})" if bases else ""
    name = name_override or node.name
    lines = [f"class {name}{suffix}:"]

    docstring = ast.get_docstring(node)
    if docstring:
        if "\n" in docstring:
            lines.append('    """')
            for doc_line in docstring.splitlines():
                lines.append(f"    {doc_line}")
            lines.append('    """')
        else:
            lines.append(f'    """{docstring}"""')

    class_methods: dict[
        str,
        tuple[
            str | None,
            ast.FunctionDef | ast.AsyncFunctionDef,
            str | None,
        ],
    ] = {}
    is_property_accessor = _load_core_definitions()._is_property_accessor_decorator
    for child in node.body:
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if child.name in class_methods and is_property_accessor(child):
                continue
            class_methods.pop(child.name, None)
            class_methods[child.name] = (None, child, None)
        elif isinstance(child, ast.Assign):
            wrapped_name, wrapper = _unwrap_method_wrapper(child.value)
            aliased = (
                class_methods.get(wrapped_name) if wrapped_name is not None else None
            )
            for assign_target in child.targets:
                if isinstance(assign_target, ast.Name):
                    if aliased is not None and wrapped_name is not None:
                        effective_wrapper = wrapper or aliased[2]
                        if assign_target.id == wrapped_name:
                            # Self-rebind such as `build = classmethod(build)`: keep
                            # the existing method entry and attach the wrapper.
                            class_methods[assign_target.id] = (
                                aliased[0],
                                aliased[1],
                                effective_wrapper,
                            )
                        else:
                            alias_of = wrapped_name if wrapper is None else None
                            class_methods.pop(assign_target.id, None)
                            class_methods[assign_target.id] = (
                                alias_of,
                                aliased[1],
                                effective_wrapper,
                            )
                    else:
                        class_methods.pop(assign_target.id, None)
        elif isinstance(child, ast.AnnAssign) and isinstance(child.target, ast.Name):
            wrapped_name, wrapper = _unwrap_method_wrapper(child.value)
            aliased = (
                class_methods.get(wrapped_name) if wrapped_name is not None else None
            )
            if aliased is not None and wrapped_name is not None:
                effective_wrapper = wrapper or aliased[2]
                if child.target.id == wrapped_name:
                    class_methods[child.target.id] = (
                        aliased[0],
                        aliased[1],
                        effective_wrapper,
                    )
                else:
                    alias_of = wrapped_name if wrapper is None else None
                    class_methods.pop(child.target.id, None)
                    class_methods[child.target.id] = (
                        alias_of,
                        aliased[1],
                        effective_wrapper,
                    )
            elif child.value is not None:
                class_methods.pop(child.target.id, None)
        elif isinstance(child, ast.Delete):
            for del_target in child.targets:
                if isinstance(del_target, ast.Name):
                    class_methods.pop(del_target.id, None)

    members: list[str] = []
    emitted_defs: dict[
        str, tuple[ast.FunctionDef | ast.AsyncFunctionDef, str | None]
    ] = {}
    for member_name, (alias_of, func_node, wrapper) in class_methods.items():
        if alias_of is not None and emitted_defs.get(alias_of) == (func_node, wrapper):
            members.append(f"    {member_name} = {alias_of}")
            emitted_defs[member_name] = (func_node, wrapper)
        else:
            extra = (wrapper,) if wrapper is not None else ()
            members.extend(
                _render_function(
                    func_node,
                    indent="    ",
                    is_method=True,
                    name_override=member_name,
                    extra_decorators=extra,
                )
            )
            emitted_defs[member_name] = (func_node, wrapper)

    if not members:
        lines.append("    ...")
        return lines

    lines.extend(members)
    return lines


def _support_import_lines(rendered_lines: list[str]) -> list[str]:
    imports: list[str] = []
    rendered_text = "\n".join(rendered_lines)
    if "Any" in rendered_text:
        imports.append("from typing import Any")
    if "ast." in rendered_text:
        imports.append("import ast")
    if "Enum" in rendered_text:
        imports.append("from enum import Enum")
    return imports


def _render_placeholder(name: str, detail: str) -> list[str]:
    if detail == "class":
        return [f"class {name}:", "    ..."]
    if detail == "function":
        return [f"def {name}(*args: Any, **kwargs: Any) -> Any: ..."]
    return [f"{name}: Any"]


def _resolve_definition_node(
    core_modules,
    module_path: Path,
    name: str,
    *,
    ast_cache: dict[Path, dict[str, ast.AST]],
    seen: set[tuple[Path, str]] | None = None,
) -> ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | None:
    resolved = module_path.resolve()
    visited = set() if seen is None else seen
    key = (resolved, name)
    if key in visited:
        return None
    visited.add(key)

    local_nodes = ast_cache.get(resolved)
    if local_nodes is None:
        try:
            tree = ast.parse(resolved.read_text(encoding="utf-8"))
        except (OSError, SyntaxError, UnicodeDecodeError):
            local_nodes = {}
        else:
            local_nodes = {
                node.name: node
                for node in tree.body
                if isinstance(
                    node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
                )
            }
        ast_cache[resolved] = local_nodes

    symbol = core_modules.load_python_module_index(resolved).symbols.get(name)
    if (
        symbol is not None
        and symbol.imported_module_path is not None
        and symbol.imported_name is not None
    ):
        return _resolve_definition_node(
            core_modules,
            symbol.imported_module_path,
            symbol.imported_name,
            ast_cache=ast_cache,
            seen=visited,
        )

    if symbol is not None and symbol.kind not in {"function", "class", "exception"}:
        return None

    node = local_nodes.get(name)
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        if ast.get_docstring(node) is None and resolved.name == "hooks.py":
            hookspecs_path = resolved.with_name("hookspecs.py")
            if hookspecs_path.is_file():
                spec_node = _resolve_definition_node(
                    core_modules,
                    hookspecs_path,
                    name,
                    ast_cache=ast_cache,
                    seen=visited,
                )
                if isinstance(spec_node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    return spec_node
        return node
    if isinstance(node, ast.ClassDef):
        return node
    return None


def _render_stub(tree: ast.Module, *, module_name: str, module_path: Path) -> str:
    core_modules = _load_core_definitions()
    module_index = core_modules.load_python_module_index(module_path)
    exported_names = dict.fromkeys(
        core_modules._python_module_public_names(module_index)
    )
    ast_cache: dict[Path, dict[str, ast.AST]] = {
        module_path.resolve(): {
            node.name: node
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        }
    }

    body_lines: list[str] = []
    for name in exported_names:
        node = _resolve_definition_node(
            core_modules, module_path, name, ast_cache=ast_cache
        )
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            body_lines.extend(_render_function(node, name_override=name))
            body_lines.append("")
            continue

        if isinstance(node, ast.ClassDef):
            body_lines.extend(_render_class(node, name_override=name))
            body_lines.append("")
            continue

        body_lines.extend(
            _render_placeholder(
                name, core_modules.python_module_symbol_detail(module_path, name)
            )
        )
        body_lines.append("")

    lines = [
        "from __future__ import annotations",
        "",
        *_support_import_lines(body_lines),
        "",
        f'"""Generated fallback stub for {module_name}."""',
        "",
        *body_lines,
    ]

    return "\n".join(lines).rstrip() + "\n"


def main() -> None:
    targets: list[Path] = []
    for module_name, target in TARGETS.items():
        source_path, tree = _load_tree(module_name)
        target.write_text(
            _render_stub(tree, module_name=module_name, module_path=source_path),
            encoding="utf-8",
        )
        targets.append(target)

    subprocess.run(
        ["uv", "run", "ruff", "check", "--fix", *map(str, targets)], check=True
    )
    subprocess.run(["uv", "run", "ruff", "format", *map(str, targets)], check=True)


if __name__ == "__main__":
    main()
