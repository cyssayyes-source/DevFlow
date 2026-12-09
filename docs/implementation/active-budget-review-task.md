# A Active Budget Follow-up Review

Read only: identify the smallest coherent implementation of design05's Run
max_active_seconds after current ModelGateway conservative timing. Root is
finishing zero-dispatch owner recovery (0028), do not modify those files or
runtime/models.py. Review scheduler/dispatch/pause/human/inputs/model/tool/process
and failure services. Identify exact ownership and durable timer boundaries,
double-counting risks (model elapsed/backoff already charged), restart semantics,
deadline interaction and needed failure trigger. Propose specific files/API and
tests. No new code/commit or schema. Scope actual accumulated Run work/backoff,
requested-pause tail, excludes queue and truly quiescent paused/human wait.
Do not erase previously charged time or assume fresh monotonic epoch survives
process restart. Avoid a second scheduler/attempt/call ledger. Report concrete
current gaps and an implementable ordering, not a generic architecture essay.

Now ec17d0d/0028 is committed. Root will start a separate narrow terminal-only
zero-history takeover for paused/cancel/deadline owners, leaving active-budget
implementation untouched until this review is complete. Please own this review
as the next continuation_sources task and report without production edits.
