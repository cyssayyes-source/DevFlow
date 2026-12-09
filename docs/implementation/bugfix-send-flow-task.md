# Send Flow Change

The user changed the required interaction on 2026-12-07:
- Clicking Send expresses the intent to start a generation task. Do not show
  an additional Windows/native confirmation or an in-app start confirmation.
- Model is configurable before Send. The later user clarification explicitly
  removes production budgets and requires a manually configurable maximum
  loop count enforced underneath. Do not use fixture budgets or huge numbers
  as a substitute for the requested semantics.
- Concrete tool approvals and questions appear in the conversation immediately
  above its input, preserving exact review, source and command checks.

The user explicitly assigned ALL of this feature change to C. The bugfix chat
continues B/C defect repair only. C was notified using the user's explicit
authorization and owns the complete implementation, including broker/agent,
main IPC/preload, renderer configuration, Send and approval placement.
No production/test code was changed for this new feature by the bugfix chat
or its subagent before release. No commands are running. Existing unrelated
changes remain intact.
Native-dialog presentation acceptance is superseded for the production flow.

The user also expects existing multi-provider SDK support and direct API Key
configuration to work for generation. ProviderEditor already implements direct
key entry and encrypted storage; providerCatalog contains multiple providers.
The current generation contract's openai/deepseek and environment mapping is
a narrower path, not the application's complete capability. C must audit and
connect existing support, coordinating backend changes when needed.

## Earlier Proposed Broker Scope (Released To C)

These paths are released to C, alongside C's existing IPC/UI scope:
- desktop/src/main/backend/generationBroker.ts
- desktop/src/main/backend/nativeDesktopAgent.ts
- desktop/tests/generation-broker.test.mjs
- desktop/tests/native-desktop-agent.test.mjs

The earlier proposal was start(handle) on the broker and agent, dispatching the original retained
intent without any dialog. Reuse the existing confirmation checks and one-shot
credential/confirm path, retaining exact context, expiry, health, full binding,
unknown outcomes and at-most-one upload. Keep legacy confirm(handle) for
existing diagnostic tests but make showMessageBox optional and fail before
secrets when legacy confirm has no UI. Production will use start only and will
not inject a native dialog. A minimal shared private method is appropriate.
Test start with a throwing dialog callback (must never be called), changed
context/readiness/expiry, duplicate start and unknown/lost confirm reply.
This is an implementation suggestion, not an active bugfix/subagent assignment.
No real credentials, paid requests or uploads were used during this handoff.
