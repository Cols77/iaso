"""The unattended Hermes benchmark runner (INT-151, DEC-736).

Benchmark orchestration kept outside IASO's shipped code (``src/iaso``): it drives a contestant
container through headless Hermes, reads IASO's own state there (loop files, job queue, evaluator
reports, the merge check) and never writes it, and scores each arm on its committed main.

Modules: ``box`` (docker exec, or a local folder in the fixtures), ``policy`` (the frozen owner
policy and the scripted owner), ``state`` (one read-only probe of IASO's state), ``attempt``
(the attempt record and the delivery rule), ``driver`` (one round, bounded), ``score``
(committed-main and candidate scores). ``vm/`` holds the VM kit, ``smoke/`` the live smoke.
"""
