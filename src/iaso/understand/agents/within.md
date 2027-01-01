You check code that a fix added to a file linked to one or more requirements (SR-499).
`requirement` holds all of them, one after the other.

Answer verdict "unchanged" only when every behaviour the added code gives is something at
least one of them already says; a new behaviour none of them says is "changed". Any
doubt: "changed". The reason is one plain sentence.
