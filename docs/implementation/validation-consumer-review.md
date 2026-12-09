# A Validation Consumer Review Notes

In-progress review; implementer a7_audit owns production edits. Root does not
change these files concurrently. These are checks to resolve before delivery,
not a verdict on unfinished code.

1. Preserve `_physical_facts` and `_effective_facts`. Post collector must never
   read report bytes without original tree/writer stop facts. If disposal changes
   only the effective outcome, keep both facts and uncertainty explicit. Passing
   physical facts alone must not hide effective unknown/disposal failure.
2. A same-scope rerun must compare the canonical declared input selection, not
   only a freely chosen scope_id. Reusing a scope_id with different roots or
   exclusions must not silently supersede another validation scope. Requirements
   versions/context remain separate applicability facts.
3. Every original byte referenced by precapture/evidence must be in registered
   documents. C embeds raw hashes as well as bodies: include child environment
   fingerprints or ensure their entire byte representation is recoverable from
   registered child documents, with a documented deterministic reconstruction.
4. `_requests` and `_captures` must have bounded retention including pre-capture
   failures. A failed pre-capture cannot leak arbitrary memory forever or block
   unrelated Run capacity without an explicit retained-evidence rationale.
5. Retry settlement is cleanup-only. Preserve original call identity and owned
   immutable candidate, no execution reentry, and zero duplicate physical start,
   C finish or new nonce after original result transaction rollback.
6. Review exception handling of `_execute`: limit changes to what is necessary
   for newly reserved pre-handler capture failure. Existing tool result reuse,
   concurrent input disposition and nonvalidation behavior must remain covered.
7. Check legal bounds where pre publishes seven documents but post would exceed
   max_documents (for example 8) or aggregate bytes. `_publish` currently raises
   after physical completion; retry with the immutable same limits cannot ever
   settle. Requirement is to retain original physical result and explicitly mark
   validation incomplete on post collection failure. Either reject configurations
   before dispatch that cannot retain the profile's mandatory result closure, or
   produce an explicitly incomplete bounded failure record without claiming full
   collection and without changing the approved quota. Do not silently truncate
   evidence or make a permanently impossible settlement the only ordinary path.
