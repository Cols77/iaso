Status: internal: the before-and-after design of the defect flow; nothing under "after" is built yet.

# How a defect goes from found to confirmed: today and after this change

**Goal.** Every defect IASO finds in itself reaches a true end, no fixer runs without a reason, and
you are asked only when there is a question you can answer.

**Status.** This is a reviewed plan. Nothing described under "after" is built, tested or landed yet.
"Today" was read in the code this loop started from (`src/iaso/selfdebug.py`, `src/iaso/debug.py`,
`src/iaso/understand/selfdebug.py`).

## The same defect, both ways

A step fails while a branch is being landed. The first fix is right about the cause but misses one
place. The second fix is complete, and reaches main inside a batch, as a different commit.

| Moment | Today | After |
|---|---|---|
| The defect is found | It is queued straight for a diagnosis, a fixer and a review. Only a report written in words is first sorted into fault or new request | It is tried again on today's main first. If it no longer happens, it is closed naming the commit that fixed it, and no fixer runs |
| The diagnosis answers | It gives a cause and a file, and the fixer always runs | It also says whether the defect can be fixed here. If not, it says why, and that reason has its own next step with no fixer |
| The first fix misses a place | The case waits for you to pick a larger model | The case records "right cause, incomplete fix". A second round starts on the same model with that finding, and you are not asked |
| The second fix passes its tests and review | Its file says resolved, though main does not have the fix, while the loop list says it waits to land | It reads "fix ready" |
| The fix reaches main inside a batch | It is not seen as landed, because the commit is a different one | It is seen as landed, by comparing the change itself |
| After landing | Nothing tries the failing step again by itself | An agent tries it again on the landed build. If it works, the defect reads "confirmed". If it fails, the same defect opens again with its history |

You answer one question today and none after.

## When the answer changes

- **A usage limit stops the round.** Today it already waits and runs again without counting a round.
  This stays, and the case now shows "waiting" with its cause.
- **The cause was wrong.** It is diagnosed again before any fix. This counts as one of the three rounds.
- **The same failure comes twice, or three rounds fail.** The defect stops. At your next turn, one
  question covers every defect stopped so far: try a larger model, or leave them parked.
- **Only your screen can show it.** It stays "landed, not confirmed" until you answer one grouped question.

## Who sees what

Today each work copy lists its own defects, and any case with a report reads "waits for the owner",
even with no question to answer. After, one list covers every work copy. Each line gives the state,
the next step, who acts and since when. The session you name as coordinator receives it at each
turn. Other sessions hear only of the defects they reported.

## Why this way, and what it costs

One set of rules decides every state and next step, so the places that show a defect cannot disagree.
The files and background worker are the ones that exist today: no new store, no permanent process.

- Each defect gets one more agent run, the check, before any diagnosis, and one after landing.
- A failing defect can use three rounds on the usual model without asking you.
- A defect that cannot be tried again by an agent goes on to diagnosis and says so.

## What stays

One work copy per defect, the independent review, the merge check, and your pick for a larger model.
The fixer never merges. A fix that changes a requirement still comes to you. No defect and no branch is
deleted.

## Built last

Defects from your other projects arrive here carrying only IASO's own error. Issues on GitHub are
read by an agent that cannot change anything, and fixed only after your yes. The older defects go
through the same flow once, starting with a run that only shows what would change.

## What will show it works

A separate evaluator plants three defects in a throwaway copy: one is fixed and confirmed without
you, one is sent to its real cause with no fixer run, and one meets a usage limit and goes on by
itself without losing a round.
