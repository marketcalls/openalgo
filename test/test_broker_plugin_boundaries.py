"""A broker plugin never imports another broker's plugin.

A plugin built by copying its family member keeps working while it reads that
member's mapping, until the member changes for its own broker. Shared family
code goes into a module both import, listed in SHARED_FAMILY_MODULES.
"""

import ast
from pathlib import Path

BROKER_ROOT = Path(__file__).resolve().parent.parent / "broker"
SHARED_FAMILY_MODULES: frozenset[str] = frozenset()


def plugin_names(root: Path) -> list[str]:
    return sorted(
        path.name for path in root.iterdir() if path.is_dir() and (path / "plugin.json").is_file()
    )


def imported_modules(source: Path) -> list[str]:
    tree = ast.parse(source.read_text(encoding="utf-8-sig"), filename=str(source))
    modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            modules.append(node.module)
    return modules


def foreign_imports(root: Path, plugin: str) -> list[str]:
    plugins = set(plugin_names(root))
    found = []
    for source in sorted((root / plugin).rglob("*.py")):
        for module in imported_modules(source):
            parts = module.split(".")
            if len(parts) < 2 or parts[0] != "broker":
                continue
            other = parts[1]
            if other in plugins and other != plugin and other not in SHARED_FAMILY_MODULES:
                found.append(f"{source.relative_to(root).as_posix()} imports {module}")
    return found


def test_every_plugin_is_found():
    plugins = plugin_names(BROKER_ROOT)
    assert "zerodha" in plugins
    assert "groww" in plugins


def test_no_plugin_imports_another_plugin():
    offending = [
        line
        for plugin in plugin_names(BROKER_ROOT)
        for line in foreign_imports(BROKER_ROOT, plugin)
    ]
    assert offending == []


def test_a_foreign_import_is_reported(tmp_path):
    for name in ("alpha", "beta"):
        (tmp_path / name / "mapping").mkdir(parents=True)
        (tmp_path / name / "plugin.json").write_text("{}", encoding="utf-8")
    (tmp_path / "alpha" / "mapping" / "order_data.py").write_text(
        "from broker.beta.mapping.transform_data import map_exchange\nimport broker.alpha.api\n",
        encoding="utf-8",
    )

    assert foreign_imports(tmp_path, "alpha") == [
        "alpha/mapping/order_data.py imports broker.beta.mapping.transform_data"
    ]
    assert foreign_imports(tmp_path, "beta") == []
