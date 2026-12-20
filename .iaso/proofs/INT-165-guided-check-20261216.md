# INT-165 guided check results

Run from the repository with `bash .iaso/proofs/INT-165-guided-check.sh`.

- GitHub Actions run for `intent/public-baseline` at `04f7fb844` completed successfully. Plugin, lint, Ubuntu, macOS and Windows jobs all passed.
- Repository description and eight topics were present.
- The social preview image was a 1280 x 640 PNG.
- `scripts/measure_turn_end.py` reported an `after_stop` peak of 534 MB. The seven idle turn-end tests passed.
- The clean-install example passed all three tests. A fresh `iaso init` reported `aligned` with no requirements.
- No background IASO processes remained in the clean folder.

The 534 MB measurement is the separate full upkeep measurement. The idle-path check is the passing seven-test run.

## GitHub recheck

- The [Actions run for the public baseline commit](https://github.com/Cols77/iaso/actions/runs/49215261459) lists all five jobs as successful. This run covers public commit `04f7fb844368e23d623fe9d16eda754d8c3f0abf`.
- At that commit, GitHub lists the README, license, contributing guide, security policy, changelog, issue templates, and the social preview image file. Repository metadata shows the description and eight topics.
- The GitHub API returned empty release and tag lists. The social preview file was checked, but whether it is applied in GitHub Settings was not verified.

## Apply the social preview

In the GitHub repository, open **Settings**. On the **General** page, scroll to **Social preview** and select **Edit**, then **Upload an image…**. Choose `docs/assets/social-preview.png` from the baseline checkout. The supplied image is 1280 × 640 pixels.

[GitHub’s social preview instructions](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/customizing-your-repository/customizing-your-repositorys-social-media-preview)
