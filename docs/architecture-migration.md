# Backend architecture migration status

This document records the implemented part of the modular-monolith migration.
The existing controlled HTTP transport, SQLite unit of work, and desktop
subprocess boundary remain unchanged.

## Implemented boundaries

- `application/workspace_protection` owns checkpoint, rollback, protection
  ports, and the workspace-protection service.
- `application/tool_execution` owns the shared before/after boundary used by
  patch and process adapters.
- `application/runs` owns public Run projections.
- `application/common/errors.py` owns `QueryError` and `RunCreationError`.
- `tools/contracts.py` owns exact native read, patch, and process bindings.
- `infrastructure/sqlite/repositories/workspace_protection.py` is the SQLite
  adapter for the protection repository.
- `api/routes/workspace_protection.py` is the dedicated checkpoint route
  dispatcher.

## Composition and compatibility

`bootstrap.py` constructs concrete protection adapters and passes them into
the runtime composition. Legacy imports under `runtime` remain thin forwards
while callers migrate. New application modules may depend on contracts and
ports. They must not import infrastructure or runtime business modules.

## Fast verification

Use focused `unittest` modules for local iteration. Protection repository,
scanner, snapshot, route, and write-boundary tests complete substantially
faster than the complete integration suite. The architecture test checks the
application dependency rule. Full integration tests remain required before a
release.
