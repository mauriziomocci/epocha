"""Dependency direction guard (spec SC-011): economy never imports demography.

The simulation layer owns the knowledge of who is a child (`child_agent_ids`)
and passes the ids into the economy, so the dependency points one way:
demography and economy are siblings under the simulation layer, never each
other's callers. A structural test, because a convention nobody checks is
broken by the first convenient import.
"""

import ast
from pathlib import Path

import epocha.apps.economy as economy_package

FORBIDDEN_PREFIX = "epocha.apps.demography"
ECONOMY_ROOT = Path(economy_package.__file__).parent
EXCLUDED_DIRS = {"tests", "migrations"}


def _economy_modules():
    for path in sorted(ECONOMY_ROOT.rglob("*.py")):
        if not EXCLUDED_DIRS.intersection(path.relative_to(ECONOMY_ROOT).parts):
            yield path


def _package_of(path: Path) -> str:
    """Dotted package that contains the module at `path` (for relative imports)."""
    parts = ("epocha", "apps", "economy", *path.relative_to(ECONOMY_ROOT).parent.parts)
    return ".".join(parts)


def _imported_modules(path: Path):
    """Yield (line, absolute dotted target) for every import in the file."""
    package = _package_of(path)
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield node.lineno, alias.name
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                anchor = package.split(".")[: len(package.split(".")) - (node.level - 1)]
                base = ".".join(anchor + ([node.module] if node.module else []))
            yield node.lineno, base
            for alias in node.names:
                yield node.lineno, f"{base}.{alias.name}"


def test_economy_never_imports_demography():
    violations = [
        f"{path.relative_to(ECONOMY_ROOT.parent.parent.parent)}:{line} imports {target}"
        for path in _economy_modules()
        for line, target in _imported_modules(path)
        if target == FORBIDDEN_PREFIX or target.startswith(FORBIDDEN_PREFIX + ".")
    ]
    assert not violations, "economy must not depend on demography:\n" + "\n".join(violations)
