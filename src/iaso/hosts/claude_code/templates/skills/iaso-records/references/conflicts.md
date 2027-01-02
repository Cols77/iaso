# The owner's answer to a conflict

Two kinds of conflict ask the owner which version of the same intent holds. The question is
the only ask: put it through the question tool once, never restate it, and never choose for
them (`{iaso} conflict choose` is the owner's own terminal). Their answer arrives through the
question tool, or in their own words in chat, which iaso reads against the question itself;
an early conflict is answered with their own typed choose.

## Before any work: another branch has this intent in flight

A line says another branch holds another version of a record ("a conflict with feat-x over
...: ask the owner now"): ask them now, in this turn, right after the write that raised it,
not at the end of the turn. Run `{iaso} conflict ask <the record, or its title's words>` and
pass exactly what it prints to the question tool: their pick is bound to that question, and a
reworded question or an option that is not one of its own records nothing. Never record a side
yourself (`decide` and `capture` refuse it). When `clarify` showed the conflict before anything
was written, the same command raises and asks it. Build nothing the conflict touches until the
owner answers; every other branch hears the answer at once.

## After a merge: two versions left in a record

`{iaso} conflicts` lists them. For each, write the question in plain words and file it
before asking: `{iaso} conflict ask <IC> --question "..." --options '<JSON of {label,
description}>'` (the labels stay the conflict's own, no record id; without these two it
files iaso's own wording). Put exactly what it prints to the owner with the question tool,
the two versions iaso adds under your words, and what each option does, included; their pick
chooses (or their own typed choose). A question that differs from what was filed applies
nothing. They may answer in chat instead: iaso reads their reply against the question and
applies it when they clearly pick one version with no change asked; otherwise the conflict
stays open. Carry nothing yourself: passing on their words is refused. If they describe a
combination, write it with `{iaso} conflict propose <IC> --file <fields.yaml>` (a YAML
mapping of the conflicting fields). It is shown as a third version and applies nothing until
they choose it.

A conflict the owner already answered before the work ("already answered by you") is decided
by that answer when the merge meets it: never ask it again; the merge then only needs
"finish the merge" (merge.md).
