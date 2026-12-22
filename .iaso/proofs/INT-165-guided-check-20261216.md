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

## Clean cloud install recheck

On 20 December 2026, the IASO runner cloned public baseline `04f7fb844` and used a fresh Claude Code configuration and a fresh consumer Git repository. Claude Code 2.1.332 installed `iaso@iaso` from the pinned checkout. The three free-shipping tests passed. The first run created the records but left them uncommitted because Git had no author identity. With repository-local author settings, a second fresh run committed the initialization as `iaso: records written`, left `.iaso/` clean, and reported `aligned · nothing checked (no requirements)`.

The runner was signed out of Claude Code. This check covered installation, initialization and the example. It did not exercise a live intent loop, clarification, or background process memory.

### Codex cloud evaluator retry

The runner loaded candidate `93f725c7e` and dispatched the onboarding proof through Codex CLI 0.173.0. The login-status command succeeded, but the live Codex call failed when it tried to refresh the access token. The evaluator returned `could not check` before exercising onboarding. This run provides no live-workflow, test or memory result.

### Codex cloud onboarding exercise

After reauthentication, the independent Codex evaluator on candidate `4f317eb09` reached its eight-minute limit and returned `could not check`. A bounded, scripted exercise then installed IASO for Codex 0.173.0 from public baseline `04f7fb844` in a fresh consumer repository on the same runner.

Codex asked whether exactly EUR 100 qualified for free shipping and left the application unchanged until the scripted reply. It then implemented the rule in its workspace sandbox. Three tests passed, with an independent assertion that EUR 99 and EUR 100 each pay EUR 5 and EUR 101 ships free. The sampler observed one IASO worker, peak combined RSS 15,524 KiB, and zero workers at its final sample.

IASO capture failed while reserving an ID because Codex protects the repository's `.git` metadata in workspace-write mode. IASO status showed zero requirements, explain found no shipping rule, and the changed files remained untraced. This demonstrates the Codex clarification and implementation turns, but it does not verify the IASO onboarding proof end to end.

### Codex cloud exercise with approved capture

The follow-up run used a fresh consumer repository and the same public baseline. Codex asked the operator to choose the exact threshold and whether the boundary qualified. After the operator supplied the scripted choice, the reviewed `iaso capture` command ran in the fixture terminal under the approved procedure. It created a proposed intent, requirement and decision. The quote was not bound to a logged owner message.

Codex resumed with its normal workspace sandbox and implemented free shipping strictly above EUR 100. All three tests passed, and a separate assertion checked the shipping fees at EUR 99, 100 and 101. IASO recorded the fixture test output as evidence. `iaso explain` resolved the rule to its intent, decision, examples, implementation and tests. The links were current. IASO still listed the three records as proposed and showed a pending question about the original wording. The headless exchange did not settle that question through Codex's synchronous question tool, and the independent evaluator has not verified this run.

Sampling started after the fixture was active. It saw one IASO worker, with peak combined resident memory of 28,256 KiB and no worker at the final sample.

## Public exposure screen

The exact public baseline tree at `04f7fb844368e23d623fe9d16eda754d8c3f0abf` was screened for common private-key markers, selected GitHub/OpenRouter/AWS credential shapes, machine-path strings, and tracked blobs over 10 MiB. No tracked text matched the selected key or credential patterns. Machine-path strings matched 418 tracked files, including 396 under the IASO log. Four tracked JSONL logs exceeded 10 MiB, ranging from about 25 to 90 MiB. No matched contents were printed.

This was a targeted scan of the already-public snapshot. It did not classify the path matches, scan the full commit history for secrets, or audit the separate local integration branch for publication. Those limits leave the independent exposure proof open. The findings above concern material already in the public tree.

The key-marker and credential-shape screen was also run across all 5,278 unique blobs reachable from the public baseline commit but absent from the existing public main history at `7aacdf0bad089db532ca4940aa4d6e3c0c875c69`. No blob matched either targeted pattern. That extends the credential screen to the branch's historical changes. It does not classify personal information, copied material or machine paths in that history, and it does not certify the local integration branch for publication.
