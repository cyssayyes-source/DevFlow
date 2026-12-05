# Backend Foundations

Session A's A0 increment provides business SQLite transactions/migrations,
admission guards, an independent health gate, immutable artifacts and trusted
credential binding. There is no production HTTP server or runnable Agent workflow
in this increment. B/C candidate adapters are developed in the same package but
are not automatically enabled or assembled by installation.

From the repository root, with [uv](https://docs.astral.sh/uv/) installed:

```powershell
uv sync --locked --extra dev
uv run --no-sync python -m devflow.check
uv run --no-sync mypy
uv run --no-sync python -m contracts.check
uv build
```

`devflow.check` runs A's runtime/storage/integration suites. Explicit component
suites use `--suite adapter_contracts` or `--all`. For B's validated graph/SDK
dependencies, run `uv sync --locked --extra dev --extra agent` first. Missing dependencies are errors, not silently
skipped capability checks. The default CI checks Windows/Linux with Python
3.12/3.13; configured jobs are not evidence they have already run remotely.

The root `pyproject.toml` owns Python requirements and `uv.lock` fixes transitive
versions. The optional `agent` group pins B's tested SDK/checkpointer combination
from its handoff; it does not authorize or configure real model requests. API
dependencies remain deferred until transport implementation. Standard-library SQLite is
required to support STRICT tables (SQLite >= 3.37). Business migrations are
packaged with the wheel; frozen contract JSON is included unchanged.

Data paths must be trusted application-owned directories outside target
workspaces. The current foundation does not establish Windows ACLs, own an OS
single-instance lock, complete startup reconcile or advertise execution-ready
health. Those are required before production bootstrap can open admission.
Each business UoW owns one connection, commits explicitly, and must not span an
external operation or `await`. Artifact I/O and secret readers are synchronous
and must be offloaded from the control event loop. Artifact metadata registration
still belongs to the runtime transaction; bytes alone are not a readable record.

See [A0 handoff](../docs/implementation/session-a-g0.md) for ownership, verified
scope, candidate compatibility and remaining gates. Full A1-A7 delivery, G0
publication and G1-G4 integration are not claimed by these foundation checks.
