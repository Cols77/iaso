# INT-165 guided check results

Run from the repository with `bash .iaso/proofs/INT-165-guided-check.sh`.

- GitHub Actions run for `intent/public-baseline` at `04f7fb844` completed successfully. Plugin, lint, Ubuntu, macOS and Windows jobs all passed.
- Repository description and eight topics were present.
- The social preview image was a 1280 x 640 PNG.
- `scripts/measure_turn_end.py` reported an `after_stop` peak of 534 MB. The seven idle turn-end tests passed.
- The clean-install example passed all three tests. A fresh `iaso init` reported `aligned` with no requirements.
- No background IASO processes remained in the clean folder.

The 534 MB measurement is the separate full upkeep measurement. The idle-path check is the passing seven-test run.
