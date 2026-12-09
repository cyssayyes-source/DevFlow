# A63 Narrow Review

Read-only review of the current A63 diff: api/profiles.py, server.py,
runtime/desktop_execution.py, desktop_readonly.py, bootstrap.py, __main__.py,
contracts/desktop_profiles_v1.py + schema. Do not edit production/tests.
No long graph/SDK tests. Source API six real cases already passed in b80_review.

Check original worker ownership under HTTP/loop cancellation and shutdown,
capture ingress; dynamic registry selection vs historical receipt; empty start
and CLI permission semantics; no implicit old catalog/profile upgrade; source
fault precedence. Reuse original A62/source/close tests; report concrete defects
with lines. Root fixed initial enable evidence: set_availability requires an
already committed artifact, so evidence is committed first, then all pristine
availability transitions commit together. Failed activation can leave a raw
evidence artifact but never a partially committed three-tool transition.

No change to A2 files/digests, no baseline frozen until review and consumers.

C found valid endpoint2048*50 pages exceed256KiB and returned422. Root fixed
whole-record byte pagination in DesktopProfilesApi._page, leaves last actual
returned cursor. Review this too. No broad graph/model tests are needed.

API currently wires dynamic queries/mutations through original owner.spawn_control
so shutdown joins them; registered_only is an explicitly constructed service
and is not exposed by default CLI. No secret or model request in tests.
