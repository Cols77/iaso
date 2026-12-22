#!/bin/sh
# SR-627: a green outside full run of the exact commit counts at the merge check.
# In two throwaway clones: GitHub CI's run of f51249098 (every job green), then the cloud
# runner's run vm-run.rj02 of 4629a6f31, each recorded with `iaso tests external` and then
# looked up the way the merge check does.
set -e
root=$(git rev-parse --show-toplevel)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
counted() {
  python -c 'from iaso.api import open_core
from iaso.boundary import fullrun
from iaso.verify import open_verify
core = open_core(".")
run = fullrun.run_of_merged_tree(core, open_verify(core))
print("merge check counts:", run["run_id"] if run else "nothing", "-", fullrun.why_not_counted(core) or "ok")'
}
for c in gh runner; do
  git clone -q --shared --no-checkout "$root" "$work/$c"
  git -C "$work/$c" remote set-url origin "$(git -C "$root" remote get-url origin)"
  git -C "$work/$c" config iaso.runner "$(git -C "$root" config --get iaso.runner)"
done
cd "$work/gh" && git checkout -q --detach f51249098
echo "== GitHub CI, commit f51249098"
iaso tests external f51249098 --github
counted
cd "$work/runner" && git checkout -q --detach 4629a6f31
echo "== cloud runner, run vm-run.rj02"
iaso tests external --runner vm-run.rj02
counted
echo "look for: two 'recorded ... passed' lines, each followed by 'merge check counts: <that run> - ok'"
