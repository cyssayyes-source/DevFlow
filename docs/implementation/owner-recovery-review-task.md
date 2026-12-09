# Owner Recovery Review Task

Read owner-recovery-task.md and the shared tree. Root is writing owners.py,
unstarted_recovery.py, scheduler.py binding, and migration 0028. Independently
review the design/code once available, especially retained evidence binding,
all execution-history exclusions, transaction CAS/replay, original worker/root
identity, data-directory/checkpoint hold lifetime, and behavior after recovery.
Do not edit production files. Report concrete findings, and useful missing
negative cases. Do not rerun unrelated broad suites. Scope is only never-dispatched
claimed Runs; full checkpoint migration/Job recovery/public admission is excluded.
