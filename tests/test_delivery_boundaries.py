"""Installed SDK modules must work independently of command and server adapters."""

import ast
from importlib.util import resolve_name
from pathlib import Path

import kinelab

ADAPTERS = {
    "cli",
    "film_cli",
    "mcp",
    "review_mcp",
    "reopen",
    "tracking",
    "context",
    "film_review",
    "research_actions",
    "supply_report",
}


def imports(path, package):
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = resolve_name("." * node.level + (node.module or ""), package)
            yield module
            if module == "kinelab":
                yield from (f"kinelab.{alias.name}" for alias in node.names)


def test_sdk_does_not_depend_on_delivery():
    root = Path(kinelab.__file__).parent
    forbidden = {"argparse", "mcp"} | {f"kinelab.{name}" for name in ADAPTERS}
    violations = []
    for path in root.rglob("*.py"):
        relative = path.relative_to(root)
        if relative.parent == Path(".") and path.stem in ADAPTERS:
            continue
        package = ".".join(("kinelab", *relative.parent.parts))
        for name in imports(path, package):
            if name.split(".")[0] in forbidden or ".".join(name.split(".")[:2]) in forbidden:
                violations.append((str(relative), name))
    assert not violations
