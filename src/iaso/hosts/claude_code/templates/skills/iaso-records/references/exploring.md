# Exploring questions in an intent loop

In an intent loop (iaso-intent), explore first, before any record is written: ask your own
exploring questions through the question tool, one per question-tool call, each building on
the last answer (what the owner means, what they will do with it, how they will see it
working), even when the automatic check says nothing needs asking. Every under-specified
part whose answer changes what gets built is asked, without a limit, each with your
recommended answer as the first option. A detail whose answer changes nothing in what gets
built is yours to settle: take your recommended answer, keep it in the intent's
`assumptions`, and list all of them in one line of your reply, so the owner can correct any.
So is a small edge case with one usual answer that is easy to change later, both (which spaces
a search ignores); ask it when a wrong choice could lose data, cost money, touch security or go
against the owner's words. Nothing is assumed silently. Once the owner says go (they type
"go" or "ok", or answer a question with "go"), ask no more exploring questions, that one
included: the remaining unknowns become labelled assumptions (`{iaso} decide ... --recommend
<it>`), which never block. Where iaso says the owner is not asked, ask none of these: settle
each the same way.

## The problem comes first

How much you ask is what `{iaso} intent open` printed for this loop, and `{iaso} intent
status` prints again. Told that the owner is not asked: ask none of this, work it out from
their words. Told to ask in one call: ask once, only what their words leave open. Else, on
small and clear loops too, the first questions are about the problem, before any detail of
what to build. Five topics: who it is for; the situation they are in; what hurts today; what
success looks like; what is out of scope. Ask one question per question-tool call, never
several topics in one: the next builds on the answer you just got. They are topics, not a
number of questions: while an answer leaves two readings, ask about that topic again, however
many times you have. What the opening request already answers, say back as the recommended
answer instead of asking it cold. Ask in the project's own words and the owner's: no record
number, and no word of iaso's they were never told.

Keep the answers in the intent you capture: `"problem": {"who": "...", "situation": "...",
"hurts": "...", "success": "...", "out_of_scope": "..."}`. Leave out a topic the owner did not
answer, never fill it yourself: the clarify gate's judge names it and you ask.

## The project's words

The notes in `.iaso/concepts/` hold the project's words, each with its one agreed meaning and
its other names: read their titles, names and summaries first. When the request or your design
uses a project word that has no note, or with another meaning than its note, ask
the owner which meaning holds, then write or correct the note before the design uses the word.
Every word used as its note says: ask nothing. Add words as loops use them, never all at once.
