# C107: Invalidate A Pending Generation Selection

The fixed, zero-argument `invalidateGenerationSelection` bridge method maps to
`generation:invalidate-selection`. Main validates the original sender/frame and
arity before invalidating its selection and agent. The operation works while
another invocation is pending and does not require opening a backend binding.
It preserves the original attempt journal and historical receipts. It cannot
cancel an already-dispatched Run or provide permission to resend an attempt.

This is the prerequisite for React conversation/model navigation during single
Send. The renderer wiring remains the next round; C107 does not enable Send.

Verification used an isolated Git tree containing these six C source/test paths
and the committed baseline, excluding other owners' working changes and the
superseded native-dialog edits. Full `npm run build:desktop` passed. The three
selected suites first passed 78/79 in 5.370s: the old fixed-channel count expected
11 rather than 12. After updating that assertion and its zero-argument fixture,
the remaining test passed in 1.148s. All 79 distinct selected cases have passing
evidence, with no skips. New tests cover invalidation during pending prepare,
zero credential reads/uploads, retained original attempts, no-backend
invalidation, and rejection of extra payloads or foreign frames.

No secret, paid request, installer, distribution or backend capability change.
All command sessions ended. The next round must await invalidation before a new
selection and must keep unknown sends resolve-only.
