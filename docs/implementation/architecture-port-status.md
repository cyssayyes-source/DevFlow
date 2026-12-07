# Plain Port Import Gate

Date: 2026-12-07. Independent check fix during A51 integration.

The implementation plan permits LangChain and Deep Agents inside graph or
adapter implementations, while runtime ports continue to carry plain Python
types. The previous AST check rejected `langchain` and dotted submodules, but
missed separately named packages such as `langchain_core`, `langchain_openai`
and `langchain_text_splitters`, and did not reject `deepagents`.

The existing integration check now includes the exact `deepagents` namespace
and the `langchain_` / `deepagents_` package families. It uses the same AST
traversal for the real ports and explicit import fixtures, including aliased
imports, `from` imports and `TYPE_CHECKING` branches. Unrelated roots are not
matched by a loose text prefix. Existing framework, adapter and production-to-
test dependency checks remain in force.

Verification: `.venv/Scripts/python.exe -m unittest
tests.integration.test_architecture -v`, 4 tests, 0.981s, no skips. The real
port scan found no current forbidden imports. No dependency, runtime behavior,
shared protocol or public capability changes are part of this patch.
