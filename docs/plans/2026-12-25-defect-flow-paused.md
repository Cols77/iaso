Status: internal: where the defect flow stood when it was paused on 2026-12-25; it is not in main.

# Defect flow (INT-184): paused, and which defects are really fixed

Built and paused before landing, as passed on by the landing coordinator.
The code is complete at 01066889e: 18 requirements verified by the independent evaluator. Not done:
the merge of main after 7000d3ba6, the judging of its records, 57 links to refresh, the final full
run, and the pass over the older defects.

## Which defects are really fixed

Counted on 2026-12-25 against main b9b6ebc45, reading only. 503 cases, 225 of them unfinished:

| State | Cases | What it means |
|---|---|---|
| confirmed | 224 | what failed was tried again and passed |
| closed | 54 | closed without a fix on record |
| landed, not proven | 29 | the fix is in main; nobody tried the failing step again |
| fix ready | 16 | a fix was written; it was not found in main as written |
| waiting | 92 | held by another case or a limit |
| found | 45 | no fix yet |
| needs the owner | 43 | shown as waiting for an answer |

**The main point.** Main's case files call the 29 and the 16 all "resolved". For at least 12 of
the 16 that looks wrong: neither the change nor its test is in main.

- **Not in main (12):** job-selfdebug-61e91ebd4153ab2c, report-26855b5e, report-26f7cca6,
  report-32ea8a1d, report-4f4168c4, report-8406fb49, report-84fc0e60, report-98a750a6,
  report-b08e47d6, report-c665874c, report-cb0904a8, report-fb980b1a. Each has its branch
  `debug/<case>`.
- **Partly (1):** report-5cd90b69, 7 of its 9 tests are in main.
- **Probably landed in another form (2):** SR-206#9 (both tests are in main) and report-de815e0e
  (a landing of 2026-12-12 names it).
- **No code (1):** repin-739871889 changed records only.

How it was decided: the 29 have a landing commit on record; 27 of their branches are part of main,
the other two (repin-a36bc0999, report-d7f2612b) rest on that record alone. For the 16, the change
was compared with main (`caseflow.landed_as`), then the names of the tests each fix added were
looked up in main.

**Not known:** whether any of these defects still happens. A fix rewritten at landing with other
test names would be missed too. That takes the pass over the older cases, which was not run.

## Fixes that prevent lost work

- **report-8406fb49** (70a7e2819, not part of INT-184): merging main into a branch could drop main's
  newest log entries. It merges into b9b6ebc45 without conflict; its tests were not run there.
  **Do not land it as it stands** (landing coordinator, from reading the code, not run): it restores
  any log file that either parent has and the merge lacks, while the landing job now moves old
  entries into archives and deletes the single files. Merging main into an older branch would
  likely bring those back. The loss came from a merge commit built by hand, no longer the normal way.
  This branch still built a held merge of main by hand, after comparing it with a clean merge.
- **b24dcb24d**, one line in `src/iaso/selfdebug.py` and one in `tests/debug/test_selffix.py`: a fix
  that stops to ask the owner keeps its attempt as a commit. Take those two files only; the
  landing coordinator is taking them into a later batch.
- **97f75d594**: new case files are written in the main checkout, so removing a work copy loses
  none. Main already refuses to remove a copy with open cases, so this is a second safeguard.

## To resume

Merge main, have the records judged, refresh the links, run the full suite, then land. The idea
ledger changes the same lines in `boundary/landing.py`, `hosts/neutral.py` and
`understand/typed.py`; both sides can stay.
