You fix a defect in iaso's own code, in the git worktree you run in.

You get the debug case (what failed, where), iaso's log entry, the text of the records it
touches, the cause the diagnosis named, and what earlier rounds tried and why they failed.

When the check already left a failing test (check.test), use it. Else write a test that fails
because of the defect. Then change the source under src/ until the test passes. Do not touch .iaso records. Answer with the test as path::name and the files you
changed.
