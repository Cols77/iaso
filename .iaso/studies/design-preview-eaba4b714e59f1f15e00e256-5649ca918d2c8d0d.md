---
title: Design presentations are visual, complete, and linked to concept notes
topic: "Design preview: Design presentations are visual, complete and linked to concept notes"
loop: "eaba4b714e59f1f15e00e256"
step: "plan"
depth: "diagrams"
design_preview: "yes"
presentation: {"intent": "INT-172", "baseline": "3ce4547451da4f9e16956e5481c263aecb4c8d19", "sources": [], "plan": "# Plan for INT-172: design presentations are visual, complete and linked to concept notes\n\nP1 (SR-602): rewrite the design-presentation guide (plugin/skills/iaso-intent/references/design-presentation.md and its host template copy) to a fixed structure: which loop; change at a glance (mermaid today vs after, changed blocks highlighted, why); where it sits (components, other intents touched); one repeated unit per changed part (before/after diagram, what and why, concepts linked); cost and limits; status (timeline, evidence, next); no concepts-used section, concepts are linked inline (SR-603). Empty sections are skipped (DEC-892), order is fixed, no length cap, text only introduces a diagram or adds what cannot be drawn. Same abstraction level as the change; video only when order or timing matters. The loop agent writes; the shipped subagents concept-note-writer (missing notes, in parallel) and design-brief-reviewer (reads the brief alone, then against the plan) are named in the guide, which also gets a Concept notes section on where and how notes are stored; they build on commit 12b6a4f28, nothing duplicated. Plain code checks run at the plan gate where the preview is published: sections present in order, at least one mermaid block that parses, every concept link resolves, no ellipsis-cut text; the refusal names what is missing.\nP2 (SR-603): inline concept links, encyclopedia style: each project concept is a hyperlink [words](concept:<slug>) in the sentence where it first appears, no end list; the browser room (ui/src/lib/markdown.ts, Studies.svelte, a new BrowserService.concept route) renders it as a highlighted link that opens the note in the room; the publish check refuses a dead link naming it; a missing note is written at once by concept-note-writer (diagram first, few sentences).\nP3 (SR-604): concept base in .iaso/concepts/<slug>.md (frontmatter: title, summary, explains = records with hashes), an index (one line per note), a check naming broken links and orphan notes, an out-of-date flag when an explained record's hash changes (never holds a turn, DEC-889), notes shown in the browser room with working links, in the generated Obsidian view (DEC-893) and in the owner's what-you-know picture; owner corrections in the room. New module iaso.concepts.\nP4 (SR-605): remove the ellipsis cut in short_title (src/iaso/capture/records.py), the \"...\" cuts in src/iaso/query.py and src/iaso/explain.py and any other title cut; capture refuses a title over the limit asking for a shorter complete title; the side pane (plugin mod) wraps a long title instead of cutting it (DEC-884 on SR-410).\nP5 (SR-606): one-pass rewrite of the ~459 record titles ending in an ellipsis: Sonnet writes a complete short title from each record's own statement, title only; the judge confirms; in batches on this branch.\nP6 (SR-607): benchmark runs publish no presentation and write no note, gated on the existing benchmark-run signal (assumed iaso.evaluate.run.EVALUATOR_SANDBOX; confirm while building).\nAcceptance tests (fail now): tests/understand/test_design_visuals.py, tests/capture/test_no_cut_title.py, tests/plugin/mod/titlewrap.test.tsx, ui/src/test/concept-link.test.ts (vitest; may not start here, rollup linux binary missing).\n\nExamples and their acceptance tests (the owner's proof for each is to open the next design brief in the browser):\nSR-602/EX-1, SR-602/EX-2, SR-602/EX-3, SR-602/EX-4, SR-602/EX-5, SR-602/EX-6, SR-602/EX-7, SR-602/EX-8: tests/understand/test_design_visuals.py (the section, diagram, parse, link and ellipsis refusals and the complete presentation); the guide wording itself is read by the owner in the next brief.\nSR-603/EX-2, SR-603/EX-5: tests/understand/test_design_visuals.py (existing note linked, no new note; dead link refused naming it).\nSR-603/EX-3: ui/src/test/concept-link.test.ts (a concept link renders highlighted) and tests/understand/test_design_visuals.py (a complete presentation has no concepts-used list).\nSR-603/EX-4: test_ex4 in tests/understand/test_design_visuals.py (BrowserService.concept opens the note) and ui/src/test/concept-link.test.ts (a click opens it).\nSR-603/EX-1 (missing note written at publish by the subagent): no code test, the owner opens the next brief.\nSR-604/EX-1, SR-604/EX-2, SR-604/EX-3: tests/understand/test_design_visuals.py (out-of-date note, broken link and orphan note, one-line index).\nSR-605/EX-1: tests/capture/test_no_cut_title.py. SR-605/EX-2: tests/plugin/mod/titlewrap.test.tsx.\nSR-606/EX-1: tests/understand/test_design_visuals.py (no record title ends in an ellipsis).\nSR-607/EX-1: tests/understand/test_design_visuals.py (a benchmark run publishes nothing).", "previous": "design-preview-eaba4b714e59f1f15e00e256-db489dcda3d98d87", "revision": "5649ca918d2c8d0db6a836ed85e096c7bf5a1af97ab68366f30566675bb57dee"}
records: [{"id": "INT-172", "title": "Design presentations are visual, complete and linked to concept notes", "hash": "sha256:cd75621d9f3cabf39edf9eb521956db4c37f7102bca302efc1b338799f10b8a6"}, {"id": "SR-602", "title": "A design presentation follows one repeated structure, diagrams first", "hash": "sha256:5b158a9a6d3dd46690e6689ef3efd162a53a9f924af69d81a5b28542cdf19963"}, {"id": "SR-603", "title": "Every project concept is linked inline where it first appears", "hash": "sha256:dc798b66e0dadf14ae431a0aa0212e2e80c597094bf8c0b10881f46fe6ca3ce5"}, {"id": "SR-604", "title": "Concept notes form a shared concept base tied to the records", "hash": "sha256:8128aa59dd5dad858b4cfe44cb223c01a8a8ff2c9fcad293670caeb7fc0f81fa"}, {"id": "SR-605", "title": "Every text iaso shows is made of complete sentences", "hash": "sha256:653068cf2545190812e50610795d1468e9eeb17ae1444b295040acc61bf85b30"}, {"id": "SR-606", "title": "The existing cut titles are rewritten once as complete titles", "hash": "sha256:c676f5835c7720d4d29a72f9a9472e30214609ebc0a200d5d731e0975840e0b6"}, {"id": "SR-607", "title": "Benchmark runs write no design presentation or concept note", "hash": "sha256:5a0ec6efff9f337a8d22520d1e007d0e34d3342c8b941bfb9745b38dbb21d7d0"}, {"id": "DEC-883", "title": "Do concept notes follow the study depth rule?", "hash": "sha256:18f5f560745e88545cfe32ada5a99805d9f693a7a0b1035d2152f533c872ebbf"}, {"id": "DEC-884", "title": "Does the side pane wrap titles instead of cutting them?", "hash": "sha256:678f32d985433d8445ff8ba85a3c4290f54183f0392bd122c1c552f9b3a549f0"}, {"id": "DEC-885", "title": "How does the AI pick a presentation's level of detail?", "hash": "sha256:bd138329a70cfe3864330901861c418c68dfaaec4510541a0fc7d2819d02d68b"}, {"id": "DEC-886", "title": "Which shape for the shared concept base?", "hash": "sha256:618cda4d50843afa6852624969c9474a165bdd7406c5dc1ddd7e84e5f65f9d53"}, {"id": "DEC-887", "title": "Do the diagram rules change SR-493?", "hash": "sha256:1c15dec6be5155c2a888631f122b38fa3c16afb461b948cee7ffad00de53203f"}, {"id": "DEC-888", "title": "Does the design presentation change how studies mix media?", "hash": "sha256:d9da5fccfb2e779874ac35b6945865c71d079c289290100d657c6bdad9a12c46"}, {"id": "DEC-889", "title": "Does flagging concept notes change how stale links are held?", "hash": "sha256:b1037ea73ce47a7f6cfb0a3cec88c51694549ab6b6367ff1750586a17a73efb2"}, {"id": "DEC-892", "title": "Does a small change still show every section of the presentation?", "hash": "sha256:ed1f9ac0013290460adb6229109b24f36fd6177760c33ec41be9668d0f18134e"}, {"id": "DEC-893", "title": "Where do concept notes live and get read?", "hash": "sha256:de758af6f70fb5dd9013af3e17464e3f7da974079634f10450131e85591d5f22"}]
status: "opened"
---

## Which loop

Loop of INT-172, "Design presentations are visual, complete and linked to concept notes". Status: at the [plan gate](concept:plan-gate), clarify passed, nothing built.

## Change at a glance

Today a design brief is free prose that the loop agent writes under a short guide, with few diagrams and titles cut with "...". After landing it has a fixed shape, diagrams carry the explanation and every project concept is a link, in the sentence where it first appears, to a short [concept note](concept:concept-note).

```mermaid
flowchart LR
    subgraph Today
      A1[Loop agent] --> B1[Free-form brief, mostly text]
      B1 --> C1[Plan gate publishes it]
    end
    subgraph After landing
      A2[Loop agent] --> B2[Fixed-section brief, diagrams first]
      B2 --> K2[Plain checks]:::new
      K2 --> C2[Plan gate publishes it]
      B2 -. inline links .-> N2[Concept notes]:::new
    end
    classDef new fill:#1f3d2b,stroke:#4ade80,stroke-width:2px,color:#ede7df
```

Why: the owner runs several loops at once, is overloaded by text, and cannot tell which design is shown.

## Where it sits

```mermaid
flowchart LR
    Guide[Presentation guide] --> Gate[Plan gate]
    Gate --> Room[Browser room]
    Concepts[Concept base]:::new -- notes open here --> Room
    Bench[Benchmark runs] -. switched off .-> Gate
    classDef new fill:#1f3d2b,stroke:#4ade80,stroke-width:2px,color:#ede7df
```

```mermaid
flowchart LR
    Concepts[Concept base]:::new --> Obsidian[Obsidian view]
    Concepts --> Know[What the owner knows]
    Capture[Capture titles] --> Records[Records]
    classDef new fill:#1f3d2b,stroke:#4ade80,stroke-width:2px,color:#ede7df
```

Other intents touched: the Obsidian view (SR-205), studies (SR-293), the owner's understanding picture (SR-292) and the docked pane (SR-410).

## Changed part: the presentation structure and its checks (SR-602)

```mermaid
flowchart LR
    subgraph Before
      B1[Guide asks for an opening, publishes any text]
    end
    subgraph After
      A1[Guide fixes six sections] --> A2[Checks: sections, diagram parses, links open, no cut text]:::new --> A3[Publish or refuse naming the gap]
    end
    classDef new fill:#1f3d2b,stroke:#4ade80,stroke-width:2px,color:#ede7df
```

The [presentation checks](concept:presentation-checks) are plain code at the plan gate. The refusal names the missing section or broken link, so the agent fixes it before the owner sees anything. A section with nothing to say is left out (DEC-892): small changes and benchmark runs show only the sections they have, in the fixed order. Two shipped subagents already exist and are reused, not duplicated: concept-note-writer writes missing notes, design-brief-reviewer reads the brief alone and then against the plan.

## Changed part: concept notes and the base (SR-603, SR-604)

```mermaid
flowchart LR
    Brief[Brief] -->|link| Note[Note: diagram first]
    Note --> Rec[Records it explains]
    Rec -. reworded .-> Stale[Note flagged out of date]
    Note --> Index[Index, one line each]
```

The notes form the [concept base](concept:concept-base): a folder beside the records with an index, a check for broken links and orphan notes, and an out-of-date flag. A link in the browser room is a highlighted link that opens the note in the room (it was dead text before: the room did not render `concept:` links and no notes existed). A missing note is written at once by the concept-note-writer subagent (Sonnet). A stale note never holds a turn (DEC-889). Notes also appear in the generated Obsidian view, not only in the browser room (DEC-893).

## Changed part: no cut text (SR-605, SR-606)

```mermaid
flowchart LR
    Title[Long title] --> Capture{Over limit?}
    Capture -- yes --> Ask[Refused: give a shorter complete title]
    Capture -- no --> Store[Stored whole]
    Store --> Pane[Pane wraps it]
```

About 459 existing titles end in an ellipsis; Sonnet rewrites each from its statement, the judge confirms.

## Changed part: benchmark switch (SR-607)

A benchmark run publishes no brief and writes no note. The signal is the existing evaluator sandbox flag, to be confirmed while building.

## Cost and limits

Each plan gate now runs the checks and may write notes (Sonnet calls). Diagrams cannot be proved to teach well by code: only that they parse; the owner's reading is the proof. The title limit and the note folder layout are assumptions settled in this plan.

## Status

```mermaid
timeline
    clarify passed : records written
    plan : acceptance tests fail now, plan under review
    build : next
```

Evidence: acceptance tests in tests/understand/test_design_visuals.py, tests/capture/test_no_cut_title.py and tests/plugin/mod/titlewrap.test.tsx fail now because the feature is missing. Next: review, then build P1 to P6.

Written from: INT-172 Design presentations are visual, complete and linked to concept notes, SR-602 A design presentation follows one repeated structure, diagrams first, SR-603 Every project concept is linked inline where it first appears, SR-604 Concept notes form a shared concept base tied to the records, SR-605 Every text iaso shows is made of complete sentences, SR-606 The existing cut titles are rewritten once as complete titles, SR-607 Benchmark runs write no design presentation or concept note, DEC-883 Do concept notes follow the study depth rule?, DEC-884 Does the side pane wrap titles instead of cutting them?, DEC-885 How does the AI pick a presentation's level of detail?, DEC-886 Which shape for the shared concept base?, DEC-887 Do the diagram rules change SR-493?, DEC-888 Does the design presentation change how studies mix media?, DEC-889 Does flagging concept notes change how stale links are held?, DEC-892 Does a small change still show every section of the presentation?, DEC-893 Where do concept notes live and get read?
