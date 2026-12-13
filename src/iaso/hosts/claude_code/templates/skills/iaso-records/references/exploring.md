# Exploring questions in an intent loop

In an intent loop (iaso-intent), explore first, before any record is written: ask your own
exploring questions through the question tool, one per question-tool call, each building on the
last answer (what the owner means, what they will do with it, how they will see it working),
even when the automatic check says nothing needs asking. Every under-specified part is asked,
details that do not change what gets built included, each with your recommended answer as the
first option; nothing is assumed silently. Once the owner says go (they type "go" or "ok"), ask
no more exploring questions: the remaining unknowns become labelled assumptions (`{iaso} decide
... --recommend <it>`), which never block.
