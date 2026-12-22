Status: current, internal: hook latency targets and measurements.

# Hook latency

The target is 2 s: no iaso hook should take longer than that at its 95th percentile (p95).

`python scripts/time_hooks.py` runs each hook 20 times on a fresh small git repository
adopted by iaso and prints the median and p95 in seconds. It times `python -m iaso hook
<event>` itself, so the figures include Python start-up and leave out the host's own cost.

Measured on Intel Core i5-6300U (2 cores, 4 threads), 14 GB RAM, Linux 7.0 x86_64, 20 runs each:

| Hook | Median | p95 | Against the 2 s target |
|------|--------|-----|------------------------|
| prompt (UserPromptSubmit) | 0.44 s | p95 0.53 s | under |
| edit (PostToolUse edit) | 0.22 s | p95 0.23 s | under |
| stop (Stop) | 0.54 s | p95 0.71 s | under |

No figure is over the target, so there is no cause to give. If a rerun shows one over 2 s,
publish the real figure here with its cause (for example a large repository, a cold disk cache
or a busy machine), not the target. A bigger repository is slower: these figures are for a
fresh small one.
