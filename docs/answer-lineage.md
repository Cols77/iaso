# Proposed stage 3 interface

Status: internal: the proposed interface between answer lineage (stage 2) and judge evidence selection (stage 3).

Call `iaso.understand.lineage.evidence_for(core, record)` for a list of dictionaries in event order. The examples in [the fixture](fixtures/answer-lineage.json) use short synthetic digests. Join `source` to the immutable reply event digest. A passage is a half-open pair of Unicode character offsets in that reply, or null for the whole reply. One source may occur under multiple targets.

Only rows with status `applicable` are record evidence. Check the entire target including its hash. `version` names the version addressed. A draft can carry forward until confirmation, after which only the confirmed wording retains that support. A later correction names its predecessor in `supersedes`. Keep earlier rows for explanation. Never promote an unresolved candidate, workflow receipt or withdrawn link. A null target can describe a request point before capture. Candidate records only route an unresolved question. Purpose and point belong to the question, independent of presentation and option labels. Ranking is downstream.

The baseline reproduction exercises Codex's native ID mapping and IASO's judge selection and approval replay against synthetic records. The three checks fail on `67f4d23d2`. See [the executable reproductions](fixtures/check_answer_lineage_baseline.py).

| Acceptance case | Expected evidence |
| --- | --- |
| Same wording within one batch, with different host IDs | The reply resolves to its own question. A partial response only supplies evidence for the answered question. |
| Rewording, retry, or asynchronous delivery | Preserve the question identity when the host or registered presentation supplies it. Keep the wording and options of the actual presentation. A repeated delivery of the same reply preserves one source. |
| Cancellation, dismissal, follow-up, workflow choice or reused label | No intent evidence arises without a reply that settles the point and a verified link. |
| Missing targets or a pre-capture question | Keep the request and point. Deliver the question and report unresolved scope until specific links are verified. |
| Multi-record reply, new requirement and correction | Connect each relevant passage to its own target. Keep the original replies and show the replacement link for the corrected passage. |
| V1 reply, draft V2, V2 confirmation and V3 edit | The reply can support V2 through confirmation. V3 has no applicable evidence from that reply. Earlier approvals replay as they did when written. |
| Undo, delayed reply, renumbering, split and supersession | An undone link stops applying. A delayed reply addresses its original point and version. A renumber carries a link when the record's identity can be verified. Split or replacement targets need explicit attribution. |
| Parallel worktrees | Shared reply identity survives across checkouts. Bindings to distinct record versions remain distinct, including when the worktrees temporarily use the same record number. |

When capture can verify a link, it can include an `answer_links` entry with the source reply, the target (`intent`, a new requirement such as `#1`, or an existing record updated in the capture), and the clarification point. A passage or superseded source is optional. `request_evidence(core, request)` lists replies that still lack a verified target. The capture appends a binding and the original reply remains the source. For a record, both `iaso show` and `iaso explain` can show the question, reply or passage, and applicability.

Codex's native result identifies each answered ID, even when wording repeats. Claude Code's wording-keyed interface is asked in separate calls when a batch would contain identical wording. If an older Claude hook or a partial Hermes result arrives with only one ambiguous reply, IASO can retain the reply and the possible presentations. The host result supplies no evidence of additional replies or of which question received it. Codex clients that supply only asynchronous prompt text lack a trusted native proof receipt.
