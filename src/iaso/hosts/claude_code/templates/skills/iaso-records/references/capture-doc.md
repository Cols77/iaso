# The capture document and the drafted questions

## `{iaso} capture --prompt <digest> --file doc.json`

One call records the read-back of a request: the intent (INT), its requirements (SR) with
given/when/then examples, and the decisions (DEC), all proposed and linked. `<digest>` is the
sha256 of the owner's message: `message_digest` in `{iaso} clarify --wait --json`.

```json
{
  "intent": {"quote": "add multiply next to add",
             "readback": "Add multiply beside add",
             "problem": {"who": "people adding prices by hand",
                         "situation": "ten of one item is ten additions",
                         "hurts": "they multiply in their head",
                         "success": "2 times 3 gives 6 in one call",
                         "out_of_scope": "floats"},
             "will": ["multiply(a, b) returns a * b"],
             "wont": ["no floats yet"],
             "assumptions": ["integers only, like add"]},
  "requirements": [{"title": "multiply returns the product",
                    "statement": "multiply(a, b) returns a * b",
                    "examples": [{"given": "a = 2 and b = 3", "when": "multiply runs",
                                  "then": "it returns 6", "quote": "2 times 3 is 6"},
                                 {"given": "a = 0", "when": "multiply runs",
                                  "then": "it returns 0"}],
                    "implemented_by": ["src/calc.py"],
                    "proof": {"plan": "run multiply 2 3 and see 6", "kind": "command"}}],
  "decisions": [{"question": "Floats too?", "chosen": "integers only",
                 "alternatives": ["floats too"], "matters": true,
                 "recommended": "integers only", "decides": ["#1"]}]
}
```

- `quote` is the owner's words, verbatim; an example's `quote` is the words it rests on.
- To add requirements or decisions to an intent that exists, name it alone: `"intent":
  "INT-###"`, with no quote and no readback. To change the intent itself, put
  `{"id": "INT-###", ...}` under `updates`; one document can do both.
- Give edge cases their own examples (here `a = 0`).
- `proof` is how the owner will see it working, matched to what changed: `kind` is
  `live-session` (anything drawn on screen), `hook`, `command` or `other`. Record the evidence
  once shown: `{iaso} proof SR-### --evidence <path> --summary "..." --passed`. Add
  `"post_merge": true` to a proof the owner agreed can only be shown after the branch lands
 : the merge check does not hold on it; the turn after the landing asks for it. Add
  `"evaluator": true` to a proof the owner picked the independent evaluator for at the proof
  question: `{iaso} evaluate proof INT-###` then checks the intent in your place.
- One earlier rule gives way to a new one: `iaso replace SR-### --file new.json` (a DEC too)
  does it in one call, once the code and tests are written. The document is `{"rule", "title",
  "quote", "examples": [{"given", "when", "then", "test": "path::name"}]}`. `quote` is the
  owner's own sentence that undoes the earlier rule; a request that only goes against it is no
  such sentence: ask them, and leave `quote` out. It names every earlier test: now on the new
  rule, still on the earlier one, or gone. The new rule waits for the judge: never call the
  earlier one replaced before it is approved.
- `supersedes: ["SR-###"]` on a requirement retires existing requirements the new one replaces
  (a `supersedes` link; capture names the old one's still-tested examples, so move them with
  `updates` first). Capture also names live requirements the new ones contradict or may change.
- `supersedes: ["DEC-###"]` on a decision retires the decisions it replaces; the new one also
  decides what they decided.
- `implemented_by` names paths that already exist; capture runs before the code, so for a file
  not written yet leave it out and link it once the file exists
  (`{iaso} link SR-### implemented_by <path>`); `decides: ["#1"]` points at the first
  requirement of this document.
- `later: [{"idea": "a side pane for the list", "why": "the list in the chat is enough"}]`,
  beside `intent`: the parts the owner agreed to put off. Each becomes an idea of the ledger,
  marked as an agent's. The same part put off again in other words names the idea it updates:
  `"same_as": "I-7"`.
- Under `updates`, `will`, `wont`, `assumptions` and `examples` replace the whole list. To add
  to the last two, send only the new ones as `add_assumptions` or `add_examples`.
- `answer_links`, beside `intent`: the owner's answers at the question tool that the records
  rest on. The judge is shown no answer that is not linked, so it asks the owner again. Link
  only an answer that is about the record. A reply they typed that iaso could not read as a
  clear answer is linked the same way: the judge reads it, and approves nothing on it:
  `"answer_links": [{"source": "sha256:...", "target": "decision:1", "point": "floats"}]`.
  `source` is the answer's digest; `target` is `intent`, `#1` (first requirement),
  `decision:1`, or the id of a record in `updates`; `point` says what it settles; add
  `"supersedes": "sha256:..."`, the earlier answer's digest, when the owner changed their
  mind. One capture links only answers given under the request `--prompt` names: for those of
  another request, capture the record again with its text unchanged, under `updates`, with
  that request's digest. `--dry-run` checks the links and writes nothing. Write the document
  first, then run the capture as the only command of its call: the guard often refuses one
  bundled with a script. To list this session's answers (digest, request, question, answer),
  with the Python iaso runs on:

  ```sh
  python - <session id> <<'PY'
  import sys
  from pathlib import Path
  from iaso.api import open_core
  for e in open_core(Path(".").resolve()).events():
      p = e.payload
      if e.kind == "question-answer" and p.get("session") == sys.argv[1]:
          print(e.digest, p.get("request"), p["question"][:70], "->", p["answer"][:70])
  PY
  ```
- An escalated request sets `"mode": "escalated"` in `intent`; then show
  `{iaso} spec show INT-###`.

## Asking about proof in Codex

Pass the JSON from `{iaso} proof SR-### --ask --host codex` to synchronous
`request_user_input`. If Codex offers only the async question tool, leave the
proof open and continue work that can proceed.

## `{iaso} clarify "<the request>" --questions q.json`

The questions you drafted, ranked by whether their answer changes what gets built; those the
records or a default already answer are dropped. How they are asked: iaso-records.

```json
[
  {"question": "Which formats can users export?",
   "options": [{"label": "CSV only", "will": ["export as CSV"]},
               {"label": "CSV and JSON", "will": ["export as CSV", "export as JSON"]}],
   "recommended": "CSV only"},
  {"question": "Who can export?",
   "options": ["each user, their own data", "admins, everyone's"],
   "recommended": "each user, their own data"}
]
```

An option is a label, or `{label, will, wont}` saying what it builds: two options that build
the same thing make the question not matter.
