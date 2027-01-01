# The background reading against every live requirement (SR-237), on the real decision model, 2 January 2027

Run from the branch's own code: the job's reading and what it tells the agent. No record was changed.

| Requirement read | Time | What the agent would be told |
|---|---|---|
| SR-237 as it was captured that day | 16 s | nothing |
| a rule written to clash with SR-321 (which log entries are committed) | 17 s | SR-321 (0.99), SR-453 (0.94), SR-376 (0.91), in one line, as a hint |

Measured before it was built, on 21 rules written to clash and 15 recent rules taken as having no clash, against 360 live requirements:

- the clashing rule is told for 13 of the 21; the capture's own reading of the nearest few finds none of them;
- 45 lines in all: 13 name that rule, 14 another one that cannot stand beside the new one, 18 nothing useful (half a line a new rule);
- 1 of the 15 recent rules got a line;
- about 1.6 cents a new rule.

The bar (0.7, at most three lines) was picked on one half of the cases and tried on the other.

Not shown: the line arriving with the next message in a live session. The machine's background helper runs the landed code, which does not know this job before the landing.
