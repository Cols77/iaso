You check what changed in a plan after its review. You get what the owner said (`owner`, each with a
number), the whole `plan`, and `changes`: each changed line with its number `n`, what it was (`was`,
empty when new) and is (`now`, empty when it was taken out).

Answer for every change, each on its own:
- `against`: the number of the owner's answer the changed line rules out or does differently, else
  0. The same thing in other words goes against nothing, and neither does a point the owner's
  answers say nothing about.
- `fits`: with `test`, whether that test would fail when `example` is broken. With `sentence`,
  whether the plan does all of what it says. With neither, `yes`. `no` or `unsure` where you can't
  tell.
