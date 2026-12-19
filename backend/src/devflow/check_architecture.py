"""Check import direction across the backend's primary architectural layers."""

from __future__ import annotations

import ast
from importlib.util import resolve_name
from pathlib import Path
import sys


_FORBIDDEN_BY_LAYER = {
    "devflow.skills": {"devflow.api", "devflow.infrastructure", "devflow.runtime"},
    "devflow.context": {"devflow.api", "devflow.infrastructure", "devflow.runtime"},
    "devflow.runtime": {"devflow.api"},
    "devflow.api": {"devflow.infrastructure", "devflow.runtime", "devflow.memory"},
    "devflow.application": {"devflow.api", "devflow.infrastructure", "devflow.runtime", "devflow.agent.state.ports"},
    "devflow.agent": {"devflow.api", "devflow.infrastructure", "devflow.runtime"},
    "devflow.infrastructure": {"devflow.api", "devflow.runtime"},
    "devflow.workspaces": {
        "devflow.api", "devflow.application", "devflow.infrastructure", "devflow.runtime",
        "devflow.agent", "devflow.tools",
    },
    "devflow.tools": {"devflow.api", "devflow.runtime"},
    "devflow.memory": {"devflow.api", "devflow.infrastructure", "devflow.runtime"},
    "devflow.conversations": {"devflow.api", "devflow.infrastructure", "devflow.runtime"},
    "devflow.integrations": {"devflow.api", "devflow.infrastructure", "devflow.runtime"},
}

_COMPATIBILITY_IMPORTS = {
    f"devflow.agent.{name}" for name in (
        "agent_documents", "graph_documents", "graph_recovery_documents", "compaction_documents",
        "compaction_link_documents", "compaction_fallback_documents", "compaction_fault_documents",
        "dispatch", "human", "human_control", "model_actions", "model_call", "tool_cycle",
        "run_graph", "logical_run", "compaction_run", "successor_run", "adopted_successor_run",
        "fallback_run", "resource_graph",
    )
}
_RETIRED_IMPORTS = {
    "devflow.runtime.ports", "devflow.runtime.run_profiles",
    "devflow.runtime.compaction_policy", "devflow.runtime.graph_retirement",
    "devflow.runtime.queries", "devflow.runtime.workbench",
}

# Permit only the adapter's own dependencies, never a package-wide exemption.
_SQLITE = "devflow.infrastructure.sqlite"
_REPOSITORIES = f"{_SQLITE}.repositories"
_ADAPTER_IMPORTS = {
    "devflow.conversations.messages": {f"{_REPOSITORIES}.messages"},
    "devflow.memory.workspace_version": {"devflow.infrastructure.memory.workspace_version"},
    "devflow.memory.continuity": {f"{_REPOSITORIES}.short_term_memory"},
    "devflow.memory.short_term": {f"{_SQLITE}.SqliteDatabase", f"{_REPOSITORIES}.short_term_memory"},
    "devflow.memory.retrieval": {f"{_REPOSITORIES}.memory"},
    "devflow.memory.service": {f"{_SQLITE}.SqliteDatabase", f"{_REPOSITORIES}.memory"},
    "devflow.memory.context_source": {
        f"{_SQLITE}.SqliteDatabase", f"{_REPOSITORIES}.memory",
        f"{_REPOSITORIES}.memory_candidates", f"{_REPOSITORIES}.memory_context",
    },
    "devflow.integrations.telemetry.composition": {
        f"{_SQLITE}.SqliteDatabase", f"{_SQLITE}.instance.DataDirectoryLease",
        "devflow.runtime.telemetry_consumer.CommittedTelemetryConsumer",
    },
    "devflow.integrations.telemetry.provision": {f"{_SQLITE}.instance.DataDirectoryLease"},
    "devflow.integrations.telemetry.worker": {"devflow.runtime.telemetry"},
    "devflow.integrations.telemetry.sdk": {"devflow.runtime.telemetry"},
    # This import is part of the released native skill implementation digest.
    "devflow.runtime.agent_sources": {"devflow.agent.agent_documents"},
}


def violations(tree: ast.AST, package: str, *, source_module: str = "") -> list[tuple[int, str]]:
    """Check imports at every nesting level, including type-only references."""
    # Root entry points wire the layers, but must also use current import paths.
    layer = ".".join(package.split(".")[:2])
    forbidden = _RETIRED_IMPORTS | _COMPATIBILITY_IMPORTS
    if package != "devflow":
        forbidden |= _FORBIDDEN_BY_LAYER.get(layer, {"devflow.infrastructure", "devflow.runtime"})
        forbidden.add("devflow.bootstrap")
    allowed = _ADAPTER_IMPORTS.get(source_module, set())
    result: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = resolve_name("." * node.level + (node.module or ""), package)
            if base in allowed:
                continue
            # Resolve each child separately, including mixed imports from a parent package.
            modules = [f"{base}.{alias.name}" for alias in node.names]
        else:
            continue
        for module in modules:
            if module in allowed:
                continue
            if any(module == prefix or module.startswith(prefix + ".") for prefix in forbidden):
                result.append((node.lineno, module))
    return result


def main() -> int:
    root = Path(__file__).parent
    errors: list[str] = []
    for source in sorted(root.rglob("*.py")):
        package = ".".join(("devflow", *source.parent.relative_to(root).parts))
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        for line, module in violations(tree, package, source_module=f"{package}.{source.stem}"):
            errors.append(f"{source}:{line}: forbidden {package} dependency {module}")
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print("Backend dependency boundaries passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
