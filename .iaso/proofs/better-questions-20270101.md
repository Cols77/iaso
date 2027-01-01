# The three improved questions, asked by iaso's own code on the real models (1 January 2027)

Cases labelled before, from the half no question was tuned on.

**SR-237, two rules (decision model).** 58 pairs where the new rule replaced the earlier one, 70 where
both stand:
- named for the owner: 31 of the 58, and 2 of the 70;
- named for the agent only, as a doubt: 10 more of the 58, and 7 of the 70;
- not named: 17 of the 58, and 61 of the 70.

On 275 pairs met by 38 real new rules, the old question put one to the owner for 18 rules, this one for 3.

**SR-722, a link whose code changed (decision model, bar 0.9).** 25 links that still held, 14 that no
longer did:
- renewed: 16 of the 25, and 3 of the 14;
- passed on to the next model: 9 of the 25, and 11 of the 14.

**SR-201, a commit and the rule it names (Haiku).** 12 commits naming their own rule, 12 naming another:
- warned: 1 of the first 12, 9 of the second;
- "cannot tell", no warning: 1 and 3.

Then in a scratch repository, with a rule saying that the monthly report lists every sale: a commit that
adds a greeting and names that rule took 0.6 s and went through. Three seconds later the session's
notes held: `the commit "Say hello to a visitor" names SR-001 but seems to have nothing to do with it`.
A second commit, which writes the report, brought no note.

**SR-237, captured live.** In the same scratch repository, a new rule "the monthly report shows one total and no
single sale" was captured. The output named the earlier rule: `SR-003 contradicts SR-001 (A monthly report
lists every sale; likely not (decision, 0.99))`, with its example and the three ways to settle it. Captured
again with the earlier rule marked as replaced, the same capture superseded it.
