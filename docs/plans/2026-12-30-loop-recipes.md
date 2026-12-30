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
