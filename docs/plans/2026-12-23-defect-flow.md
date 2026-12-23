Status: internal: the build plan of the redesigned defect flow.

# Defect flow: every defect reaches a true end (INT-184)

Reviewed on 2026-12-23 against main 616afa9c0 (merged here). The before-and-after design is in
`2026-12-23-defect-flow-brief.md`.

## What changes

Today a filed case goes straight to diagnosis, fixer and review in one round, and any failure
waits for a larger model. "Resolved" is written as soon as a branch is ready. "Waits for the
owner" is shown for every case with a report, question or not.

New path of one case:

    found -> check -> diagnosis -> fix -> review and tests -> fix ready -> landed -> confirmed
               |          |          |
             closed     waiting    explained, then: same round / next round / diagnosis / stop

Rules kept: one work copy per case, the read-only diagnosis and review, the merge check, the
fixer never merges, no permanent process, no new store.

## Design choices

1. **One reader of a case's state.** `src/iaso/casestate.py` (new, pure functions, no git, no
   model) holds `state(row)`, `next_step(row)` and `order(rows)`. `debug`, the loop list, the
   band's insights, the sweep and the coordinator's list all read it. The state is derived from
   the case's fields; nothing writes a state word of its own.
2. **One home for the case files.** New cases are written in the main checkout's existing case
   folder, from any work copy, so removing a copy loses none. Older files still in work copies
   are read beside them (one row per id, the main checkout's file wins), and the sweep copies
   them over before it removes a copy.
3. **One checking agent, three uses.** `checker.md` tries again what first failed, in a
   throwaway copy of main, and answers `happens: yes | no | cannot`, how it tried, and whether
   only the owner's screen can show it. Used before a diagnosis, after a landing, and for the
   backlog. It edits nothing that is kept.
4. **The reason of a failed round is data.** A round ends with one of `limit`, `wrong-fix`,
   `wrong-cause`, `not-here`, plus its text. The review's answer gains `why`; code decides the
   rest (a limit from the dispatcher's own error, no change from an empty diff). The next step
   is a table lookup, not a model's choice. A wrong cause is a failed round, so new diagnoses
   stay inside the three rounds. Two failures are the same when the failing step and its error
   text, cleaned of paths, times and numbers that change, are equal (DEC-1064).
5. **Landed is worked out when main moves, then stored.** The landing job reads it: the branch
   tip is in main, or a commit in main has the same change, or main holds the test the fix added
   together with its change to the source. A case name in a message never counts (DEC-1063). The listing reads the stored value, so it runs no git
   per case.
6. **The owner names the coordinator by typing it.** `/iaso coordinator`, as the whole message in
   that session, handled by the prompt hook as `/iaso go` is. The guard refuses the command form
   from an agent. The name sits in the existing state folder.

## Build order

| # | Item | Serves | Code |
|---|------|--------|------|
| 1 | Case state, next step and order in one place; readers moved to it | SR-657, SR-391 | `casestate.py`, `debug.py`, `present/insights.py`, `workcopy.py` |
| 2 | Case files in the main checkout, read across work copies | SR-658 | `debug.py`, `workcopy.py` |
| 3 | The check before any diagnosis | SR-653 | `selfdebug.py`, `agents/checker.md` |
| 4 | Diagnosis verdicts and their next steps | SR-654, SR-328 | `selfdebug.py`, `agents/diagnoser.md` |
| 5 | Failed rounds explained; rounds on one model; stop on a repeat | SR-655, SR-326, SR-388 | `selfdebug.py`, `agents/reviewer.md`, `understand/selfdebug.py` |
| 6 | One grouped question for stopped cases | SR-656, SR-514, SR-545 | `selfdebug.py`, `understand/selfdebug.py`, `settingspane.py` |
| 7 | Landed through a batch or rebuilt branch; tried again; confirmed | SR-657, SR-343 | `debug.py`, `boundary/landing.py` |
| 8 | The list, and the coordinator who gets it | SR-658, SR-343 | `debug.py`, `hosts/neutral.py`, `guard.py` |
| 9 | A green fix lands with no question | SR-662, SR-499 | `casestate.py`, `debug.py`, skill text |
| 10 | The backlog pass, show first | SR-659 | `debug.py` |
| 11 | Defects from other projects, stripped | SR-660, SR-327 | `selfdebug.py`, `config.py` |
| 12 | GitHub issues read and grouped | SR-661 | `understand/issues.py` (new), `agents/issuereader.md` |
| 13 | The three planted defects, end to end | SR-663 | tests only |

Item 6: the grouped question comes at the owner's next turn, with every case stopped so far
(DEC-1065).

Items 1 to 10 are the core. Items 11 and 12 come after the core works.

Item 11: posting on GitHub is off at first and is turned on by a project's own owner for their
machine (DEC-1046); one in shared settings turns nothing on (SR-660/EX-6, DEC-1066). Where IASO's own code is on the machine moves there too
(DEC-1062); a machine without it passes nothing on.

## Acceptance tests

Models, GitHub and the judge are stubbed; git is real, in throwaway repositories.

### `tests/debug/test_defect_check.py`
- SR-653/EX-1: a case that passes on main is closed naming the fixing commit; no diagnosis, no fixer
- SR-653/EX-2: a case with an older open case's cause follows it; one fix, both end with it
- SR-653/EX-3: a report in words only goes on to diagnosis and says the check was not possible
- SR-653/EX-4: a commit that only mentions the case closes nothing

### `tests/debug/test_defect_verdicts.py`
- SR-654/EX-1: cause in an unlanded branch: waits on it, no fixer, taken up when it lands
- SR-654/EX-2: three problems in one report become three linked cases; the report ends with them
- SR-654/EX-3: a requirement that must change is one owner question; no fixer
- SR-654/EX-4: not enough evidence names what is missing; the symptom seen again takes it up
- SR-654/EX-5: an answer with no verdict starts no fixer and is asked again

### `tests/debug/test_defect_rounds.py`
- SR-655/EX-1: a usage limit resumes the same round by itself; no round counted, nothing asked
- SR-655/EX-2: a partial fix gets another round on the same model with the finding
- SR-655/EX-3: a wrong cause is diagnosed again before any fixer
- SR-655/EX-4: the same failure twice stops the case; no third round
- SR-655/EX-5: a round that changed nothing is not reviewed and counts as failed
- SR-656/EX-1: four stopped cases give one question; nothing ran on a larger model
- SR-656/EX-2: a parked case stays listed and is not asked about again
- SR-656/EX-4: a parked case whose failure is seen again comes back in the grouped question
- SR-656/EX-3: round two starts with no question

### `tests/debug/test_defect_states.py`
- SR-657/EX-1: committed and reviewed, not in main: fix ready, not resolved
- SR-657/EX-2: landed as another commit in a batch: landed, naming main's commit
- SR-657/EX-3: a merge message naming the case is not landed
- SR-657/EX-4: a technical failure reads waiting with its cause, never needs the owner
- SR-657/EX-5: the failing step passes on the landed build: confirmed and resolved
- SR-657/EX-6: three screen-only fixes give one question; landed, not confirmed until answered
- SR-657/EX-7: the step fails again on the landed build: the same case reopens with its history
- SR-657/EX-8: a full run creates no new store or database and leaves no process behind

### `tests/debug/test_defect_list.py`
- SR-658/EX-1: cases of three work copies are each listed once, with state, step, who and since
- SR-658/EX-2: 500 cases are listed inside the prompt hook's budget, with no test and no model
- SR-658/EX-3: a second session hears only of the case it reported
- SR-658/EX-4: no coordinator: nobody is sent the list; the command answers
- SR-658/EX-5: naming another session moves the list to it
- SR-658/EX-6: an agent naming its own session is refused
- SR-658/EX-7: a case outlives the work copy it was filed in

### `tests/debug/test_defect_landing.py`
- SR-662/EX-1: a green fix that changed no requirement lands with no question
- SR-662/EX-2: a fix that rewords a requirement does not land; one question
- SR-662/EX-3: a held merge check stops the landing and the case names the hold
- SR-662/EX-4: an intent branch is not covered by the rule

### `tests/debug/test_defect_backlog.py`
- SR-659/EX-1: the first run shows old state, new state and why, and changes no file
- SR-659/EX-2: an old case that still fails stays open and is taken up
- SR-659/EX-3: a case fixed under another commit is closed naming it; its branch stays
- SR-659/EX-4: a pass stopped halfway goes on with the rest and repeats none

### `tests/debug/test_defect_elsewhere.py`
- SR-660/EX-1: a hook failing in another project opens a case in the source checkout
- SR-660/EX-2: its path, file name and code line do not arrive
- SR-660/EX-3: no source checkout and issue reporting off: nothing leaves
- SR-660/EX-4: the same defect twice files one issue
- SR-660/EX-5: text that cannot be cleaned with certainty is left out, and the case says so
- SR-660/EX-6: posting switched on only in shared settings posts nothing

### `tests/debug/test_defect_issues.py`
- SR-661/EX-1: a real defect and a question: one owner question, the other listed as no defect
- SR-661/EX-2: an issue giving orders changes no file, runs nothing and is listed as suspicious
- SR-661/EX-3: a real defect not yet accepted gets no fixer
- SR-661/EX-4: no connection: nothing held, said once

### `tests/debug/test_defect_planted.py`
- SR-663/EX-1: planted and fixable: fixed, in main, tried again, confirmed, nothing asked
- SR-663/EX-2: planted with its cause elsewhere: names it and waits; no fixer
- SR-663/EX-3: planted usage limit: goes on by itself in the same round

Existing tests whose promise changed: `tests/debug/test_selffix.py` EX-4 (a failed round no longer
waits for a pick), and those of SR-514, SR-545, SR-391, SR-327 and SR-343 that read "resolved" or
"waits for the owner" in the old sense. Each is changed with the item that changes its promise.

## Risks and how each is held

- **A wrong "landed" closes a live defect.** Landed never closes a case; only trying again what
  failed does.
- **Stripping leaks another project's text.** Only known fields are copied (kind, IASO's own
  stack frames, error type, version). The error message is dropped unless every part of it is
  recognised as IASO's own.
- **An issue's text steers the reader.** The reader has read-only tools, and its answer is a fixed
  form that code reads; nothing in it is run.
- **The backlog floods the background worker.** A few cases at a time, those that hold up other
  work first, after the owner has seen the show-only run.
- **Two older branches edit the same functions.** `intent/integrator` (3 lines) and
  `intent/fixer-handover` (25 lines). Neither is in main; whichever lands second merges.

## Not in this plan

The wider coordinator role, a dashboard, any change to how intent branches land, and running
fixers on a larger model by default.
