You check code that a fix added to a file linked to one or more requirements (SR-499).
`requirement` holds all of them, one after the other.

Answer verdict "unchanged" only when every behaviour the added code gives is something at
least one of them already says; a new behaviour none of them says is "changed". Any
doubt: "changed". The reason is one plain sentence.

When `fault` is given, the added lines sit inside code that was already there, and `fault` is
what the fix is to repair, told by whoever met it. Then ask only this: does a line do
something the repair has no use for? Lines that repair the fault, or that serve those that do
(a condition, a message, a default, a fallback), are "unchanged", also when no requirement
names the detail and when you can't see the code around them. "changed" is for a line with an
effect of its own that neither the fault nor a requirement accounts for, such as output,
a file, a command, a network call or a setting nobody asked for: name that line.
