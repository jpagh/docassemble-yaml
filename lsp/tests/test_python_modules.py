from __future__ import annotations

import os
import time
from collections.abc import Generator
from pathlib import Path

import pytest

from docassemble_lsp.core import build_workspace_index
from docassemble_lsp.core.python_modules import (
    clear_module_index_cache,
    compute_da_object_subclasses,
    load_python_module_index,
    module_completion_members,
    python_module_symbol_detail,
    resolve_python_symbol_chain,
)
from docassemble_lsp.core.workspace import WorkspaceIndex


@pytest.fixture(autouse=True)
def _clear_cache() -> Generator[None, None, None]:
    clear_module_index_cache(None)
    yield
    clear_module_index_cache(None)


def _write_py_file(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")


def test_module_index_cache_hits(tmp_path: Path) -> None:
    """load_python_module_index returns cached result on repeated calls."""
    mod_path = tmp_path / "mymodule.py"
    _write_py_file(mod_path, "FOO = 1\n")

    # First call — parses and caches.
    index1 = load_python_module_index(mod_path)
    assert "FOO" in index1.symbols

    # Second call — should hit cache (same object).
    index2 = load_python_module_index(mod_path)
    assert "FOO" in index2.symbols
    assert index2 is index1


def test_module_index_reparsed_on_mtime_change(tmp_path: Path) -> None:
    """load_python_module_index re-parses when file mtime changes."""
    mod_path = tmp_path / "mymodule.py"
    _write_py_file(mod_path, "VERSION = 1\n")

    # First call — caches the index.
    index1 = load_python_module_index(mod_path)
    assert index1.symbols["VERSION"] is not None

    # Modify the file and advance mtime.
    _write_py_file(mod_path, "VERSION = 2\n")
    future = time.time() + 60
    os.utime(mod_path, (future, future))

    # Second call — mtime mismatch, should re-parse.
    index2 = load_python_module_index(mod_path)
    assert index2 is not index1


def test_module_index_reparsed_on_back_to_back_write(tmp_path: Path) -> None:
    mod_path = tmp_path / "mymodule.py"
    mod_path.write_text("VERSION = 1\n", encoding="utf-8")
    index1 = load_python_module_index(mod_path)
    assert index1.symbols["VERSION"] is not None
    mod_path.write_text("VERSION = 22\n", encoding="utf-8")
    index2 = load_python_module_index(mod_path)
    assert index2 is not index1


def test_module_index_clear_single_path(tmp_path: Path) -> None:
    """clear_module_index_cache removes only the specified path."""
    mod_a = tmp_path / "module_a.py"
    mod_b = tmp_path / "module_b.py"
    _write_py_file(mod_a, "A = 1\n")
    _write_py_file(mod_b, "B = 2\n")

    # Load both modules (both cached).
    index_a = load_python_module_index(mod_a)
    index_b = load_python_module_index(mod_b)
    assert "A" in index_a.symbols
    assert "B" in index_b.symbols

    # Clear only module_a.
    clear_module_index_cache([mod_a])

    # module_a should be re-parsed (cache miss).
    index_a_reloaded = load_python_module_index(mod_a)
    assert "A" in index_a_reloaded.symbols
    assert index_a_reloaded is not index_a

    # module_b should still be cached.
    index_b_again = load_python_module_index(mod_b)
    assert index_b_again is index_b


def test_imported_module_uses_workspace_index(tmp_path: Path) -> None:
    pkg = tmp_path / "docassemble" / "demo"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "utils.py").write_text("FOO = 1\n")
    (pkg / "helpers.py").write_text("from . import utils\n")
    idx = build_workspace_index([tmp_path])
    helpers_index = load_python_module_index(pkg / "helpers.py", workspace_index=idx)
    assert "utils" in helpers_index.symbols
    sym = helpers_index.symbols["utils"]
    assert sym.imported_name == "utils"
    assert sym.imported_module_path is not None
    assert sym.imported_module_path.resolve() == (pkg / "__init__.py").resolve()


def test_resolve_python_symbol_chain_cross_module(tmp_path: Path) -> None:
    pkg = tmp_path / "docassemble" / "demo"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "utils.py").write_text("FOO = 1\n")
    (pkg / "helpers.py").write_text("from .utils import FOO\n")
    idx = build_workspace_index([tmp_path])
    result = resolve_python_symbol_chain(
        pkg / "helpers.py", ("FOO",), workspace_index=idx
    )
    assert len(result) == 1
    assert result[0].path == (pkg / "utils.py").resolve()


def test_imported_module_alias_target_points_to_import_line(tmp_path: Path) -> None:
    pkg = tmp_path / "docassemble" / "demo"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "utils.py").write_text("FOO = 1\n")
    main = pkg / "main.py"
    main.write_text("import docassemble.demo.utils as u\n")
    idx = build_workspace_index([tmp_path])
    index = load_python_module_index(main, workspace_index=idx)
    sym = index.symbols["u"]
    assert sym.target is not None
    assert sym.target.path.resolve() == main.resolve()
    assert sym.target.line == 0
    assert sym.imported_module_path.resolve() == (pkg / "utils.py").resolve()


def test_imported_module_no_alias_target_is_module_file(tmp_path: Path) -> None:
    pkg = tmp_path / "docassemble" / "demo"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    mymod = tmp_path / "mymod.py"
    mymod.write_text("BAR = 2\n")
    main = pkg / "main.py"
    main.write_text("import mymod\n")
    idx = build_workspace_index([tmp_path])
    index = load_python_module_index(main, workspace_index=idx)
    sym = index.symbols["mymod"]
    assert sym.target is not None
    assert sym.target.path.resolve() == mymod.resolve()
    assert sym.target.line == 0


def test_relative_module_alias_target_points_to_import_line(tmp_path: Path) -> None:
    pkg = tmp_path / "docassemble" / "demo"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "utils.py").write_text("FOO = 1\n")
    main = pkg / "main.py"
    main.write_text("from . import utils as u\n")
    idx = build_workspace_index([tmp_path])
    index = load_python_module_index(main, workspace_index=idx)
    sym = index.symbols["u"]
    assert sym.target is not None
    assert sym.target.path.resolve() == main.resolve()
    assert sym.target.line == 0


def test_imported_symbol_target_is_none(tmp_path: Path) -> None:
    pkg = tmp_path / "docassemble" / "demo"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "utils.py").write_text("FOO = 1\n")
    main = pkg / "main.py"
    main.write_text("from .utils import FOO\n")
    idx = build_workspace_index([tmp_path])
    index = load_python_module_index(main, workspace_index=idx)
    sym = index.symbols["FOO"]
    assert sym.target is None
    assert sym.imported_module_path is not None
    assert sym.imported_module_path.resolve() == (pkg / "utils.py").resolve()


def test_imported_unresolved_module_alias_target_points_to_import_line(
    tmp_path: Path,
) -> None:
    pkg = tmp_path / "docassemble" / "demo"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    main = pkg / "main.py"
    main.write_text("import nonexistent_xyz_12345 as nonexistent\n")
    idx = build_workspace_index([tmp_path])
    index = load_python_module_index(main, workspace_index=idx)
    sym = index.symbols["nonexistent"]
    assert sym.target is not None
    assert sym.target.path.resolve() == main.resolve()
    assert sym.target.line == 0
    assert sym.imported_module_path is None


def test_module_alias_registers_secondary_module_target(tmp_path: Path) -> None:
    pkg = tmp_path / "docassemble" / "demo"
    pkg.mkdir(parents=True)
    (pkg / "data").mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "utils.py").write_text("FOO = 1\n")
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'demo'\n")
    main = pkg / "main.py"
    main.write_text("import docassemble.demo.utils as u\n")
    idx = build_workspace_index([tmp_path])
    targets = idx.symbol_registry.get("u")
    assert targets is not None
    paths = {t.path.resolve() for t in targets}
    assert main.resolve() in paths
    assert (pkg / "utils.py").resolve() in paths


def test_compute_da_object_subclasses_with_workspace(tmp_path: Path) -> None:
    pkg = tmp_path / "docassemble" / "demo"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "mymodel.py").write_text("class MyThing(DAObject):\n    pass\n")
    idx = build_workspace_index([tmp_path])
    result = compute_da_object_subclasses(
        [pkg / "mymodel.py"],
        workspace_index=idx,
    )
    assert "MyThing" in result


def test_da_object_subclass_via_dunder_all(tmp_path: Path) -> None:
    pkg = tmp_path / "docassemble" / "demo"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "internal.py").write_text(
        "from docassemble.base.util import DAObject\n"
        "class Thing(DAObject):\n    pass\n"
        "__all__ = ['Thing']\n"
    )
    (pkg / "public.py").write_text("from .internal import Thing as PublicThing\n")
    idx = build_workspace_index([tmp_path])
    subclasses = compute_da_object_subclasses(
        [pkg / "internal.py", pkg / "public.py"], workspace_index=idx
    )
    assert "Thing" in subclasses
    assert "PublicThing" in subclasses


def test_da_object_reexport_plain_class_excluded(tmp_path: Path) -> None:
    pkg = tmp_path / "docassemble" / "demo"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "internal.py").write_text(
        "class PlainHelper:\n    pass\n__all__ = ['PlainHelper']\n"
    )
    (pkg / "public.py").write_text(
        "from .internal import PlainHelper as PublicHelper\n"
    )
    idx = build_workspace_index([tmp_path])
    subclasses = compute_da_object_subclasses(
        [pkg / "internal.py", pkg / "public.py"], workspace_index=idx
    )
    assert "PublicHelper" not in subclasses
    assert "PlainHelper" not in subclasses


def test_da_object_reexport_attribute_base(tmp_path: Path) -> None:
    pkg = tmp_path / "docassemble" / "demo"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "internal.py").write_text(
        "import docassemble.base.util as util\nclass Thing(util.DAObject):\n    pass\n"
    )
    (pkg / "public.py").write_text("from .internal import Thing as PublicThing\n")
    idx = build_workspace_index([tmp_path])
    subclasses = compute_da_object_subclasses(
        [pkg / "internal.py", pkg / "public.py"], workspace_index=idx
    )
    assert "Thing" in subclasses
    assert "PublicThing" in subclasses


def test_da_object_reexport_multiple_bases(tmp_path: Path) -> None:
    pkg = tmp_path / "docassemble" / "demo"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "internal.py").write_text(
        "class JsonMixin:\n    pass\nclass Thing(JsonMixin, DAObject):\n    pass\n"
    )
    (pkg / "public.py").write_text("from .internal import Thing as PublicThing\n")
    idx = build_workspace_index([tmp_path])
    subclasses = compute_da_object_subclasses(
        [pkg / "internal.py", pkg / "public.py"], workspace_index=idx
    )
    assert "Thing" in subclasses
    assert "PublicThing" in subclasses


def test_load_python_module_index_empty_file(tmp_path: Path) -> None:
    mod_path = tmp_path / "empty.py"
    _write_py_file(mod_path, "")
    index = load_python_module_index(mod_path)
    assert index.symbols == {}
    assert index.exported_names is None


def test_load_python_module_index_syntax_error(tmp_path: Path) -> None:
    mod_path = tmp_path / "broken.py"
    _write_py_file(mod_path, "def broken(:\n")
    index = load_python_module_index(mod_path)
    assert index.symbols == {}


def test_load_python_module_index_non_utf8(tmp_path: Path) -> None:
    mod_path = tmp_path / "nonutf8.py"
    mod_path.write_bytes(b"\xff\xfe\x00\x00")
    index = load_python_module_index(mod_path)
    assert index.symbols == {}


def test_load_python_module_index_all_export_valid(tmp_path: Path) -> None:
    mod_path = tmp_path / "with_all.py"
    _write_py_file(mod_path, '__all__ = ("FOO",)\nFOO = 1\n')
    index = load_python_module_index(mod_path)
    assert index.exported_names == ("FOO",)
    assert "FOO" in index.symbols


def test_load_python_module_index_function_parameters(tmp_path: Path) -> None:
    mod_path = tmp_path / "parameters.py"
    _write_py_file(
        mod_path,
        "def sample(first, /, second='x', *, required, option=1, **kwargs):\n"
        "    return None\n",
    )

    parameters = load_python_module_index(mod_path).symbols["sample"].parameters

    assert [(kind, name) for kind, name, _default in parameters] == [
        ("posonly", "first"),
        ("pos", "second"),
        ("kwonly", "required"),
        ("kwonly", "option"),
    ]
    assert parameters[0][2] is None
    assert parameters[1][2] == "'x'"
    assert parameters[2][2] is None
    assert parameters[3][2] == "1"


def test_load_python_module_index_all_export_missing(tmp_path: Path) -> None:
    mod_path = tmp_path / "all_missing.py"
    _write_py_file(mod_path, '__all__ = ("MISSING",)\n')
    index = load_python_module_index(mod_path)
    assert index.exported_names == ("MISSING",)
    assert "MISSING" in index.symbols


def test_load_python_module_index_all_export_non_strings(tmp_path: Path) -> None:
    mod_path = tmp_path / "all_numbers.py"
    _write_py_file(mod_path, "__all__ = [1, 2]\n")
    index = load_python_module_index(mod_path)
    assert index.exported_names is None


def test_load_python_module_index_class_inheritance_chains(tmp_path: Path) -> None:
    mod_path = tmp_path / "classes.py"
    _write_py_file(mod_path, "class A: pass\nclass B(A): pass\nclass C(B): pass\n")
    index = load_python_module_index(mod_path)
    assert index.symbols["A"].bases == ()
    assert index.symbols["B"].bases == ("A",)
    assert index.symbols["C"].bases == ("B",)


def test_load_python_module_index_daobject_subclass(tmp_path: Path) -> None:
    mod_path = tmp_path / "mything.py"
    _write_py_file(mod_path, "class MyThing(DAObject): pass\n")
    index = load_python_module_index(mod_path)
    assert index.symbols["MyThing"].bases == ("DAObject",)


def test_compute_da_object_subclasses_multi_level(tmp_path: Path) -> None:
    pkg = tmp_path / "docassemble" / "demo"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "mymodel.py").write_text(
        "class A(DAObject): pass\nclass B(A): pass\nclass C(B): pass\n"
    )
    idx = build_workspace_index([tmp_path])
    result = compute_da_object_subclasses([pkg / "mymodel.py"], workspace_index=idx)
    assert result == {"DAObject", "A", "B", "C", "DAEmpty"}


def test_compute_da_object_subclasses_diamond(tmp_path: Path) -> None:
    pkg = tmp_path / "docassemble" / "demo"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "mymodel.py").write_text(
        "class A(DAObject): pass\nclass B(DAObject): pass\nclass C(A, B): pass\n"
    )
    idx = WorkspaceIndex.empty_for_roots((tmp_path.resolve(),))
    result = compute_da_object_subclasses([pkg / "mymodel.py"], workspace_index=idx)
    assert result == {"DAObject", "A", "B", "C", "DAEmpty"}


def test_clear_module_index_cache_bulk(tmp_path: Path) -> None:
    mod_a = tmp_path / "module_a.py"
    mod_b = tmp_path / "module_b.py"
    _write_py_file(mod_a, "A = 1\n")
    _write_py_file(mod_b, "B = 2\n")
    index_a = load_python_module_index(mod_a)
    index_b = load_python_module_index(mod_b)
    clear_module_index_cache(None)
    index_a_reloaded = load_python_module_index(mod_a)
    index_b_reloaded = load_python_module_index(mod_b)
    assert index_a_reloaded is not index_a
    assert index_b_reloaded is not index_b


def test_clear_module_index_cache_repeated(tmp_path: Path) -> None:
    mod_path = tmp_path / "module.py"
    _write_py_file(mod_path, "X = 1\n")
    load_python_module_index(mod_path)
    clear_module_index_cache([mod_path])
    clear_module_index_cache([mod_path])
    index_reloaded = load_python_module_index(mod_path)
    assert "X" in index_reloaded.symbols


def test_python_module_symbol_detail_function_docstring(tmp_path: Path) -> None:
    mod_path = tmp_path / "mymod.py"
    _write_py_file(mod_path, 'def foo():\n    """My doc."""\n')
    assert python_module_symbol_detail(mod_path, "foo") == "function"


def test_python_module_symbol_detail_reexport(tmp_path: Path) -> None:
    pkg = tmp_path / "docassemble" / "demo"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "other.py").write_text("FOO = 1\n")
    (pkg / "main.py").write_text("from .other import FOO as BAR\n")
    result = python_module_symbol_detail(pkg / "main.py", "BAR")
    assert result == "symbol"


def test_python_module_symbol_detail_resolves_workspace_import(tmp_path: Path) -> None:
    pkg = tmp_path / "docassemble" / "demo"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "utils.py").write_text("class Foo: pass\n")
    (pkg / "main.py").write_text("from .utils import Foo\n")
    idx = build_workspace_index([tmp_path])
    assert (
        python_module_symbol_detail(pkg / "main.py", "Foo", workspace_index=idx)
        == "class"
    )


def test_python_module_symbol_detail_reexport_cycle(tmp_path: Path) -> None:
    pkg = tmp_path / "docassemble" / "demo"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "mod_a.py").write_text("from .mod_b import x as a\n")
    (pkg / "mod_b.py").write_text("from .mod_a import a as x\n")
    result = python_module_symbol_detail(pkg / "mod_a.py", "a")
    assert result == "symbol"


def test_module_completion_members_empty(tmp_path: Path) -> None:
    mod_path = tmp_path / "empty.py"
    _write_py_file(mod_path, "")
    assert module_completion_members(mod_path, ()) == {}
    assert module_completion_members(mod_path, ("missing",)) == {}


def test_module_completion_members_public_only(tmp_path: Path) -> None:
    mod_path = tmp_path / "mymod.py"
    _write_py_file(mod_path, "FOO = 1\n_BAR = 2\n")
    result = module_completion_members(mod_path, ())
    assert result == {"FOO": "symbol"}


def test_module_completion_members_class_methods(tmp_path: Path) -> None:
    mod_path = tmp_path / "mymod.py"
    _write_py_file(
        mod_path, "class MyClass:\n    def pub(self): pass\n    def _priv(self): pass\n"
    )
    result = module_completion_members(mod_path, ("MyClass",))
    assert result == {"pub": "method", "_priv": "method"}


def test_module_completion_members_resolves_workspace_import(tmp_path: Path) -> None:
    pkg = tmp_path / "docassemble" / "demo"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "utils.py").write_text("class Foo:\n    def bar(self) -> int: return 1\n")
    (pkg / "main.py").write_text("from .utils import Foo\n")
    idx = build_workspace_index([tmp_path])
    members = module_completion_members(pkg / "main.py", ("Foo",), workspace_index=idx)
    assert members == {"bar": "method"}


def test_clear_module_index_cache_directory_evicts_children(tmp_path: Path) -> None:
    a = tmp_path / "a.py"
    a.write_text("X=1\n")
    b = tmp_path / "b.py"
    b.write_text("Y=1\n")
    index_a = load_python_module_index(a)
    index_b = load_python_module_index(b)
    clear_module_index_cache([tmp_path])
    assert load_python_module_index(a) is not index_a
    assert load_python_module_index(b) is not index_b


def test_module_index_resolves_class_method_aliases(tmp_path: Path) -> None:
    mod_path = tmp_path / "da_obj.py"
    _write_py_file(
        mod_path,
        "class DAObject:\n"
        "    def initialize_attribute(self, *pargs, **kwargs):\n"
        "        pass\n"
        "    initializeAttribute = initialize_attribute\n",
    )
    members = module_completion_members(mod_path, ("DAObject",))
    assert members == {
        "initialize_attribute": "method",
        "initializeAttribute": "method",
    }
    targets = resolve_python_symbol_chain(mod_path, ("DAObject", "initializeAttribute"))
    assert len(targets) == 1
    assert targets[0].line == 1


def test_module_index_clears_overwritten_class_method_before_alias(
    tmp_path: Path,
) -> None:
    mod_path = tmp_path / "rebound.py"
    _write_py_file(
        mod_path,
        "class Thing:\n"
        "    def f(self):\n"
        "        pass\n"
        "    f = None\n"
        "    alias = f\n"
        "    def g(self):\n"
        "        pass\n"
        "    del g\n"
        "    g_alias = g\n",
    )
    members = module_completion_members(mod_path, ("Thing",))
    assert members == {}
    assert resolve_python_symbol_chain(mod_path, ("Thing", "f")) == []
    assert resolve_python_symbol_chain(mod_path, ("Thing", "alias")) == []
    assert resolve_python_symbol_chain(mod_path, ("Thing", "g_alias")) == []


def test_module_index_preserves_wrapped_methods_and_aliases(tmp_path: Path) -> None:
    mod_path = tmp_path / "wrapped.py"
    _write_py_file(
        mod_path,
        "class Factory:\n"
        "    def build(cls):\n"
        "        pass\n"
        "    build = classmethod(build)\n"
        "    alias = build\n"
        "    def helper():\n"
        "        pass\n"
        "    helper = staticmethod(helper)\n",
    )
    members = module_completion_members(mod_path, ("Factory",))
    assert members == {"build": "method", "alias": "method", "helper": "method"}
    assert len(resolve_python_symbol_chain(mod_path, ("Factory", "build"))) == 1
    assert len(resolve_python_symbol_chain(mod_path, ("Factory", "alias"))) == 1


def test_module_index_preserves_property_getter_over_setter_and_deleter(
    tmp_path: Path,
) -> None:
    mod_path = tmp_path / "props.py"
    _write_py_file(
        mod_path,
        "class Box:\n"
        "    @property\n"
        "    def value(self):\n"
        "        return 1\n"
        "    @value.setter\n"
        "    def value(self, v):\n"
        "        pass\n"
        "    @value.deleter\n"
        "    def value(self):\n"
        "        pass\n"
        "    alias = value\n",
    )
    value_targets = resolve_python_symbol_chain(mod_path, ("Box", "value"))
    alias_targets = resolve_python_symbol_chain(mod_path, ("Box", "alias"))
    assert len(value_targets) == 1
    assert len(alias_targets) == 1
    assert value_targets[0].line == 2
    assert alias_targets[0].line == 2


def test_stub_generator_render_class_handles_wrappers_rebinding_and_deletes() -> None:
    import ast
    import importlib.util

    script_path = (
        Path(__file__).resolve().parents[1]
        / "scripts"
        / "update_vendored_docassemble_base_util.py"
    )
    spec = importlib.util.spec_from_file_location("stub_gen", script_path)
    assert spec is not None and spec.loader is not None
    stub_gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(stub_gen)

    tree = ast.parse(
        "class Sample:\n"
        "    def build(cls):\n"
        "        pass\n"
        "    pre_alias = build\n"
        "    build = classmethod(build)\n"
        "    post_alias = build\n"
        "    def dropped(self):\n"
        "        pass\n"
        "    dropped = None\n"
        "    dropped_alias = dropped\n"
        "    def moved(self):\n"
        "        pass\n"
        "    kept_alias = moved\n"
        "    del moved\n"
        "    @property\n"
        "    def value(self):\n"
        "        return 1\n"
        "    @value.setter\n"
        "    def value(self, v):\n"
        "        pass\n"
    )
    class_node = tree.body[0]
    assert isinstance(class_node, ast.ClassDef)
    rendered = "\n".join(stub_gen._render_class(class_node))
    assert "@classmethod\n    def build(cls)" in rendered
    assert "    post_alias = build" in rendered
    # `pre_alias` was captured before `classmethod(build)` so it stays an instance def.
    assert "    def pre_alias(cls)" in rendered
    assert "pre_alias = build" not in rendered
    assert "dropped" not in rendered
    assert "def moved(" not in rendered
    assert "def kept_alias(self)" in rendered
    assert "@property\n    def value(self)" in rendered
    assert "def value(self, v" not in rendered


def test_vendored_util_stub_exposes_daobject_method_aliases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from docassemble_lsp.core import python_modules

    monkeypatch.setattr(python_modules, "_environment_module_path", lambda _name: None)
    resolution = python_modules.resolve_python_module_source(
        "docassemble.base.util", workspace_index=WorkspaceIndex.empty()
    )
    assert resolution.source_kind == "vendored"
    assert resolution.path is not None
    members = module_completion_members(resolution.path, ("DAObject",))
    assert "initialize_attribute" in members
    assert "initializeAttribute" in members
    assert "reinitialize_attribute" in members
    assert "reInitializeAttribute" in members
