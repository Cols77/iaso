# Exploring questions in an intent loop

In an intent loop (iaso-intent), explore first, before any record is written: ask your own
exploring questions through the question tool, one per question-tool call, each building on the
last answer (what the owner means, what they will do with it, how they will see it working),
even when the automatic check says nothing needs asking. A choice that changes what gets built
is asked with your recommended answer as the first option; only a detail that does not is a
labelled assumption (`{iaso} decide ... --recommend <it>`). Once the owner says go (they type
"go" or "ok"), ask no more exploring questions: the remaining unknowns become labelled
assumptions, which never block.
