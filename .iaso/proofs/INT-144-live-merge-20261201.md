# INT-144 live demonstration: a merge in a scratch repository (2026-12-01)

Run in the owner's live session against main e046fb7b8 (batch 3), in a throwaway repository set up
with `iaso init` and the same judge as this repository. Three requirements changed on both main
and feat-x, then `git merge --no-commit feat-x`, then `iaso conflicts`.

| Record | main | feat-x | What iaso did |
|---|---|---|---|
| Deadline reminders: statement | A reminder is sent one day before the deadline. | One day before the deadline, a reminder is sent. | settled, no question: main's wording kept, feat-x's noted on the record and in the staged copy |
| Relay checks: a test link | tests/test_relay_pins.py | tests/test_relay_v2.py | merged field by field, no question |
| Export: EX-1 expects | the export has 3 rows and a total line | the export has 3 rows, newest first | one question |

The settled record:

```
statement: A reminder is sent one day before the deadline.
...
Other wording of What it says (feat-x): One day before the deadline, a reminder is sent.
```

The one question, as drawn for the question tool:

```
"Export": main and feat-x changed it in different ways. Which version holds? Words in [brackets]
differ; the rest is shared.

given 3 open tasks, when the owner exports, then the export has 3 [main: rows and a total line |
feat-x: rows, newest first]

- Keep main's version: Keeps main's version as the one that holds; the other is dropped.
  Gives up: rows, newest first
- Keep feat-x's version: Keeps feat-x's version as the one that holds; the other is dropped.
  Gives up: rows and a total line
- Both: Writes one version from both as you say; neither holds as it reads until you see it.
  Gives up the quick answer: you must word it yourself
```

A first attempt used "Each reminder goes out one day before its deadline." against "A reminder is
sent on the day before the deadline."; the judge read a difference in scope (every reminder
against a single one) and left it as a question, as a doubt should.
