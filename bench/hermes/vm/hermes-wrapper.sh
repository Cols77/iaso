#!/bin/bash
# Count each Hermes launch; give a one-shot without one a usage file so helper tokens are measured.
n=$(date +%s%N)
oneshot=0; has_usage=0
for a in "$@"; do [[ $a == -z ]] && oneshot=1; [[ $a == --usage-file ]] && has_usage=1; done
printf '%s\t%s\t%s\n' "$n" "$oneshot" "$has_usage" >> /round-budget/calls.tsv
if (( oneshot && !has_usage )); then
  exec /root/.local/bin/hermes-real "$@" --usage-file "/round-budget/helper-usage-$n.json"
fi
exec /root/.local/bin/hermes-real "$@"
