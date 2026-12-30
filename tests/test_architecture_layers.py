"""Cheap structural checks; inspect local imports, including those inside functions."""
from __future__ import annotations

import ast
from collections.abc import Iterator
from graphlib import CycleError, TopologicalSorter
from importlib.util import resolve_name
from pathlib import Path
import subprocess
import sys

import pytest

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "basswiesn" / "app"
ENTRY_POINTS = ("basswiesn.app.main", "basswiesn.app.routers", "basswiesn.app.api")
WEB_HELPERS = ("shared", "lab_dependencies", "station_requests", "provider_access")


def imports(tree: ast.Module, package: str, *, eager: bool = False) -> Iterator[tuple[int, str]]:
    for node in tree.body if eager else ast.walk(tree):
        if isinstance(node, ast.Import):
            for name in node.names:
                yield node.lineno, name.name
        if isinstance(node, ast.ImportFrom):
            parent = resolve_name("." * node.level + (node.module or ""), package)
            for name in node.names:
                yield node.lineno, f"{parent}.{name.name}"


def test_import_check_handles_relative_aliases_and_lazy_imports():
    source = """def start():
    from ..routers import multiroom as zones
    from basswiesn.app import main
    import json, basswiesn.app.api as web
"""
    tree = ast.parse(source)
    assert not list(imports(tree, "basswiesn.app.services", eager=True))
    assert list(imports(tree, "basswiesn.app.services")) == [
        (2, "basswiesn.app.routers.multiroom"), (3, "basswiesn.app.main"), (4, "json"), (4, "basswiesn.app.api")
    ]


@pytest.mark.parametrize(("module", "upstream"), [
    ("adapters.soundtouch_client", "services.live_radio_reconnect"),
    ("services.lab_diary", "services.lab_room_state"),
    ("services.lab_link_trace", "services.lab_room_state"),
    ("core.protocol_identity", "core.device_ingress"),
])
def test_shared_logic_does_not_import_its_orchestrator(module, upstream):
    # A local import can hide a backwards edge at startup. A STOP must not
    # need the reconnect worker, nor should a trace load the room lifecycle.
    path = APP.joinpath(*module.split(".")).with_suffix(".py")
    package = "basswiesn.app." + module.rpartition(".")[0]
    parent = "basswiesn.app." + upstream
    for line, name in imports(ast.parse(path.read_bytes(), filename=str(path)), package):
        assert name != parent and not name.startswith(parent + "."), (path, line, name)


def test_inner_layers_never_import_web_entry_points():
    violations = []
    for layer in ("services", "adapters", "repositories", "db", "models", "core"):
        for path in sorted((APP / layer).rglob("*.py")):
            package = ".".join(path.parent.relative_to(ROOT).parts)
            for line, name in imports(ast.parse(path.read_bytes(), filename=str(path)), package):
                if any(name == root or name.startswith(root + ".") for root in ENTRY_POINTS):
                    violations.append(f"{path.relative_to(ROOT)}:{line}: {name}")
                # Reading a radio must not depend on executing a restart.
                if layer == "services" and name.startswith("basswiesn.app.services.maintenance_reboot"):
                    violations.append(f"{path.relative_to(ROOT)}:{line}: prefer radio_snapshot to {name}")
    assert not violations, "Pass dependencies at composition time:\n" + "\n".join(violations)


@pytest.mark.parametrize("folder", ("api", "routers"))
def test_router_queries_live_in_the_repository_layer(folder):
    violations = []
    for path in (APP / folder).rglob("*.py"):
        tree = ast.parse(path.read_bytes(), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            receiver = node.func.value
            if isinstance(receiver, ast.Name) and receiver.id in {"db", "session"} and node.func.attr in {
                "get", "get_one", "query", "execute", "scalar", "scalars", "connection", "bulk_save_objects",
            }:
                violations.append(f"{path.name}:{node.lineno} {node.func.attr}")
    assert not violations, violations


def test_operation_failures_do_not_require_a_web_server():
    # Keep HTTP status translation at the API boundary, not in reusable services.
    modules = (
        "core/rejections", "services/zone_request", "services/zone_start", "services/lab_scenes",
        "services/device_readiness", "services/display_preview", "services/setup_planning",
        "services/setup_inspection", "services/radio_snapshot", "services/recovery_execution",
        "services/system_settings", "services/orion_reporting", "services/preset_writer",
        "services/native_album", "services/native_log_analysis",
    )
    for module in modules:
        path = APP / (module + ".py")
        tree = ast.parse(path.read_bytes(), filename=str(path))
        names = {name.split(".")[0] for _, name in imports(tree, ".".join(path.parent.relative_to(ROOT).parts))}
        assert not names.intersection({"fastapi", "starlette"}), path


def test_feature_routes_do_not_import_other_handlers_to_do_their_work():
    # Application composition belongs to main. Only web helpers (which have
    # no routes themselves) may be shared by two endpoint modules.
    violations = []
    package = "basswiesn.app.routers"
    for path in sorted((APP / "routers").rglob("*.py")):
        tree = ast.parse(path.read_bytes(), filename=str(path))
        for line, name in imports(tree, ".".join(path.parent.relative_to(ROOT).parts)):
            if not name.startswith(package + "."):
                continue
            other = name.removeprefix(package + ".").partition(".")[0]
            if other not in WEB_HELPERS:
                violations.append(f"{path.name}:{line}: {name}")
    assert not violations, "Extract a shared service or web adapter:\n" + "\n".join(violations)


def test_routes_do_not_discard_background_task_handles():
    violations = []
    for folder in ("api", "routers"):
        for path in (APP / folder).rglob("*.py"):
            tree = ast.parse(path.read_bytes(), filename=str(path))
            aliases = {alias.asname or alias.name for node in ast.walk(tree)
                       if isinstance(node, ast.ImportFrom) and node.module == "asyncio"
                       for alias in node.names if alias.name in {"create_task", "ensure_future"}}
            for node in ast.walk(tree):
                if not isinstance(node, ast.Expr) or not isinstance(node.value, ast.Call):
                    continue
                callee = node.value.func
                if (isinstance(callee, ast.Name) and callee.id in aliases) or (
                    isinstance(callee, ast.Attribute) and callee.attr in {"create_task", "ensure_future"}
                ):
                    violations.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert not violations, "Hand detached work to a listener-owned service: " + ", ".join(violations)


def test_direct_top_level_imports_are_acyclic():
    modules = {
        ".".join(path.relative_to(ROOT).with_suffix("").parts).removesuffix(".__init__"): path
        for path in APP.rglob("*.py")
    }
    graph = TopologicalSorter()
    for module, path in sorted(modules.items()):
        tree = ast.parse(path.read_bytes(), filename=str(path))
        package = ".".join(path.parent.relative_to(ROOT).parts)
        for _, name in imports(tree, package, eager=True):
            # "from pkg import child" can name a submodule or re-export a symbol.
            target = name if name in modules else name.rpartition(".")[0]
            if target in modules and target != module:
                graph.add(module, target)
    try:
        graph.prepare()
    except CycleError as exc:
        pytest.fail("Direct import cycle: " + " -> ".join(exc.args[1]))


def test_importing_a_shared_boundary_does_not_initialize_the_apps():
    # Test in a fresh interpreter: the pytest process has already imported main.
    code = """
import sys
from importlib import import_module
from fastapi import APIRouter, FastAPI

prefix = 'basswiesn.app.routers.'
helpers = {prefix + name for name in sys.argv[1:]}
for name in sorted(helpers):
    module = import_module(name)
    if any(isinstance(value, (APIRouter, FastAPI)) for value in vars(module).values()):
        raise SystemExit(f'Web helper defines or imports endpoints: {name}')

import basswiesn.app.services.alarm_engine
import basswiesn.app.services.zone_start
import basswiesn.app.services.playback_statistics
import basswiesn.app.services.legacy_setup_jobs
import basswiesn.app.services.legacy_setup_preview
import basswiesn.app.services.preset_bindings
import basswiesn.app.services.preset_status
bad = {name for name in sys.modules if name.startswith(prefix) and name not in helpers}
bad.update({'basswiesn.app.main', 'basswiesn.app.api'} & sys.modules.keys())
if bad:
    raise SystemExit(sorted(bad))
"""
    subprocess.run([sys.executable, "-B", "-c", code, *WEB_HELPERS], cwd=ROOT, timeout=30, check=True)
