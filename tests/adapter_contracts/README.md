# Shared Adapter Checks

The entry point is `python -m devflow.check --suite adapter_contracts` from the
repository root after installing the backend and the adapters' optional
dependencies. The runner discovers each suite explicitly, including namespace
directories, and exits nonzero when a requested suite is empty or fails.

Ownership:

| File | Owner | Evidence scope |
| --- | --- | --- |
| `test_providers.py`, `../models/provider_fixtures.py` | B | Common Provider assertions and offline transport factories |
| `test_execution_backend.py`, `execution_factories.py` | C | Controlled backend and Windows real backend where supported |
| `README.md`, `../integration/test_architecture.py`, `devflow.check`, CI entry | A | Shared invocation, test isolation and dependency direction |

Factories and fixtures must remain under `tests/`. The production package does
not import them. The same public assertions must run for every implementation;
adapter-specific cases supplement them rather than weakening the shared cases.
Factories own shutdown and temporary test resources. Unknown execution and
missing capabilities must not be translated into successful completion.

G0 component checks do not satisfy G3 T23/T24: those require the production
ModelGateway/runtime composition, both configured real providers and the actual
Windows supervision evidence. Linux uses the controlled backend only; a passing
Linux job does not establish a Linux isolation implementation. Skips and fixture
checks must remain distinct from verified external capabilities.
