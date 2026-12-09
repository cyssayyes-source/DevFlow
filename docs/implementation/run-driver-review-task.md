# A51 Driver Review

Read-only scope: `runtime/run_driver.py`, the new original-owner callbacks in
`runtime/dispatch.py`, and their interactions with lifecycle capture, human/input
receipts, finalization and original supervisor cleanup. Do not edit these files.

The driver is an internal same-process loop for an originally profiled Run with
no execution history. Public generation/bootstrap remains closed. It must not
invent old-owner recovery or arbitrary failure authorization. Retry stale-source
and completion/new-input races currently have no graph return port and must
produce an explicit refusal with the original candidate/attempt/claim preserved.

Check actual callback task context propagation, exact original adapter selection,
zero-history/duplicate start, passive wait cancellation, maintenance idle, pause
generation/answer ordering, original cancellation/failure cleanup, and uncertain
control without advancing. The retained loop must not have permanent lifecycle
privilege. Review production behavior, not merely fixture callback results.

Root is implementing the driver. The coordinator subtask owns dispatch.py and
test_graph_owner_access.py; the test subtask owns test_run_driver.py. Report any
specific issue with actual repro or defensible production path and focused fix.
