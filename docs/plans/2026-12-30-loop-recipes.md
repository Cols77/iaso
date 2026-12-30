Status: internal: the plan of tailored intent loops; only step 1 is worked out.

# Loop recipes (INT-192)

A recipe is one file with a loop's whole setup. Loops, the loop's browser page and evaluations
read the same file.

| Step | Delivers | Requirements |
|---|---|---|
| 1 | The recipe, and loops that start from one | SR-713, SR-714 |
| 2 | Evaluations that compare recipes for one model | SR-717 |
| 3 | The page that sets a loop up | SR-715 |
| 4 | The page that follows a running loop | SR-716 |

## What exists, and is reused

- The benchmark's recipes (`bench/opus/recipes/*.toml` on `bench/opus-round1`, read by `recipe` in
  `round1.py`): agent model and effort, iaso or not, notes file or not, the levels text, a model
  per part. That format is kept and moves into `src/iaso`; the benchmark then reads iaso's.
- `levels.parse` checks the levels; a loop already keeps its own in its state (`levels`,
  `profile`), and the owner's pick is bound to the logged answer (`understand/profile.py`).
- Every part's model passes through `modelmenu.pick`: one place to let a loop's recipe answer
  first. Its callers name no loop today, so the loop is found as `levels` finds it.

## Step 1

1. `src/iaso/recipes.py`: read, check and list recipes. Ready-made ones are the three profiles; the
   owner's are in the machine's own iaso folder. New key: `skip`, the steps left out. Unknown
   names are refused with their line. The check on entries in the owner's name is refused in a
   recipe, although a machine's own levels can set it.
2. `modelmenu.pick`: the open loop's recipe first, then the owner's pick for the machine.
3. `understand/profile.py`: the opening question offers the machine's default, then the owner's
   recipes, then the ready-made ones. The question tool takes four options, so with more recipes
   it offers the last used and names the others. The answer sets the whole recipe.
4. `understand/cmd_intent.py`: a skipped plan review or proof moves the loop on with the state
   `skipped`, never `passed`. Clarify can't be skipped: without it there is no intent to build.
   What reads the stages (the band, the loops list, the merge check) treats `skipped` as not done.

SR-714 widens the question of SR-709, and both stand: the three profiles stay, recipes join them.

## Risks

- A skipped proof must not reach the merge check as shown: tested first.
- The first benchmark round is frozen on its own version and folder; nothing here touches either.
- `levels.py` also changes on `intent/checks-in-settings-pane`; step 1 starts after that lands.

## As built

- An evaluation runs recipes with `iaso evaluate simple --recipe A --recipe B [--times N]`, or one
  recipe on a case folder with `iaso evaluate case <folder> --recipe A --runs-dir runs`. The first
  request opens a real intent loop and the stand-in owner picks the recipe at the loop's opening
  question, so a loop and an evaluation take one file the same way. The run prints what its loop
  was set to and keeps it as `setup` in `kept/<run>/run.json`; a run whose loop never took the
  recipe is said and not counted.
- With a paid model the several-recipe form runs nothing until the owner agreed to the expected
  price (`--price-agreed`); a free model needs no yes.
- `iaso evaluate compare <folder> [--json]` ranks saved runs without running or spending anything.
- The owner's own recipes are read from the `recipes` folder beside the machine's levels file, both
  under the home folder: a trial with a throwaway home (HOME set for the iaso process) touches
  neither. `trial`, `landing` and `full` are ready-made and need no file.
- The loop's page is served by the browser room: `src/iaso/browser/service.py` (`loop_map`, `loop`,
  `save_recipe`, `change_loop`), its HTTP routes in `server.py`, the rules in `looppage.py`. The
  browser tests of the page are `ui/tests/e2e/loop.spec.ts`.
- A recipe that skips the proof: the agent is told when it is picked and at the build, evidence
  offered while the loop is open is refused, and the end of the loop says `proof (skipped)`. The
  merge check still looks for each proof itself.
- Where the machine's levels decide (main's checkout, merges, entries in the owner's name) a loop's
  own level counts when it is the harder one, never the softer. A loop's turn-end checks hold until
  the turn that finished it is over.
