"""Every function, method, class and module constant has a docstring, including private and nested ones.

Ruff's docstring rules (`D`) only cover public names, and `pydoclint`
only checks docstrings that exist. This test closes the gap without
another tool. A module constant's docstring is the string on the line
after it. See CONTRIBUTING.md, "Code style".
"""

import ast
from pathlib import Path

from conftest import ROOT

SOURCES = sorted((ROOT / "gift_finder").rglob("*.py"))
"""Every Python file in the package."""


def undocumented(path: Path) -> list[str]:
    """Functions and classes in a file that have no docstring.

    Args:
        path: A Python file.

    Returns:
        "file:line name" for each one.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"))
    kinds = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    return [
        f"{path.relative_to(ROOT)}:{node.lineno} {node.name}"
        for node in ast.walk(tree)
        if isinstance(node, kinds) and not ast.get_docstring(node)
    ]


def constant_name(node: ast.stmt) -> str | None:
    """The name a module-level statement assigns, when it is a public constant.

    Args:
        node: A statement at the top of a module.

    Returns:
        The UPPER_CASE name, or None. ``LOG`` (each module's logger) needs no docstring.
    """
    targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
    names = [t.id for t in targets if isinstance(t, ast.Name)]
    return next((n for n in names if n.isupper() and not n.startswith("_") and n != "LOG"), None)


def undocumented_constants(path: Path) -> list[str]:
    """Module constants not followed by a docstring.

    Args:
        path: A Python file.

    Returns:
        "file:line NAME" for each one.
    """
    body = ast.parse(path.read_text(encoding="utf-8")).body
    missing = []
    for node, after in zip(body, [*body[1:], None], strict=True):
        name = constant_name(node)
        documented = isinstance(after, ast.Expr) and isinstance(after.value, ast.Constant)
        if name and not (documented and isinstance(after.value.value, str)):
            missing.append(f"{path.relative_to(ROOT)}:{node.lineno} {name}")
    return missing


def test_every_function_and_class_has_a_docstring():
    missing = [name for path in SOURCES for name in undocumented(path)]
    assert not missing, "Add a Google-style docstring to:\n" + "\n".join(missing)


def test_every_module_constant_has_a_docstring():
    missing = [name for path in SOURCES for name in undocumented_constants(path)]
    assert not missing, "Add a docstring on the line after:\n" + "\n".join(missing)
