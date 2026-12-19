# A0 Credential Binding

`application.common.credentials.ProviderBinding` is a frozen, non-secret configuration
value with `config_id`, `config_version`, `provider_id`, `api_profile`, `endpoint`,
`credential_ref`, `purpose="generation"`, and `trusted_local_development=False`.
It normalizes base URLs and validates the OpenAI/DeepSeek profile pairing.
HTTP is available only with explicit trusted local development configuration
and a literal loopback address or `localhost`. No DNS/network request is made.

`TrustedCredentialResolver(bindings, *, secret_reader)` implements the narrow
`CredentialResolver.resolve(binding) -> SecretValue` port. The injected reader
receives only the exact registered credential reference. Unknown, modified,
outdated and revoked bindings fail before reading secrets. `register(binding)`
requires a newer version for changed/revoked configurations;
`revoke(config_id, *, expected_version)` rejects stale management commands.
Configuration changes and secret reads are serialized within this process.

Only trusted bootstrap/configuration management may call registration methods.
Renderer proposals, model messages and per-request overrides must never reach
them directly. A resolver capability is not HTTP authentication, Run generation
authorization or a substitute for runtime admission. No probe token is accepted.
B's model binding requires an explicit composition adapter to this port; this
module does not reinterpret or modify B's DTOs.

Secrets redact `repr`/`str` and reject pickle serialization; transports explicitly
call `reveal()` immediately before a request to the bound endpoint. Do not log,
persist, copy into checkpoints, or pass the revealed value to tool environments.
Reader exceptions are replaced with a bounded generic error. A secret already
returned cannot be recalled by revocation; the transport must disable redirects
and use the exact binding, and the runtime must prevent subsequent attempts.

This is an in-process trusted configuration primitive, not persistent Run
configuration, OS-vault integration, durable revocation, or a generation
authorization workflow. The caller must restore trusted configuration and
revocation facts before admitting requests after restart. No real secrets are
read by tests. Async callers must move a potentially blocking secret reader off
the event loop. No credentials or other resources need closing here.

For durable management, `SqliteProviderConfigurations(database)` stores immutable
non-secret versions, the current version/revocation pointer, and append-only
audit. `register(binding, expected_version=None)` creates a configuration;
replacement requires the current expected version and a newer binding version.
`revoke(config_id, expected_version=...)` retains history. Explicit historical
`get(config_id, version=...)` does not authorize execution.

`PersistentCredentialResolver(configurations, secret_reader=...)` rechecks the
entire current binding before and after secret I/O. It holds no database
transaction across that I/O. Use it when durable revocation is required; OS-vault
integration and Run configuration snapshots still belong to later composition
and runtime work. The in-process resolver remains available for isolated callers.
