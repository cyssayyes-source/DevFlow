# A63 Original Profile Projection

Implement only in the three A63 contract files you already own. Do not freeze or
commit. The current ProfileRecord response incorrectly hardcodes today's policy
numeric values, adapter/capability versions and capability list. A62 deliberately
allows reading an internally valid original profile that differs from today's
preset; snapshot/prepare alone rejects DESKTOP_PROFILE_PRESET_CHANGED. Its
existing permanent test uses timeout_seconds=59. API must preserve that original
value without treating it as storage corruption or replacing it with 60.

Make response-only Policy fields bounded like FrozenRunProfile (policy_id Id,
version positive safe integer, output 1..1048576, timeout 1..3600, calls 1..128).
ModelProfile should use the existing frozen DTO without current adapter or
capability consts. Capabilities should be bounded unique Id values as original
profile (max1024), not caller-selected permissions. Keep Proposal unchanged and
keep registration preset behavior unchanged. Clarify this is a historical
projection, never activation/grant. Add codec roundtrip of valid older numeric
values/versions and invalid bounds/types; revise former const rejection tests.
Run only the contract tests. Root adds actual HTTP/SQLite history regression.
