Status: internal, historical: findings of the 2026-12-01 token optimisation trials.

# IASO token optimisation findings and roadmap

No runtime change qualified for landing. In paired trials with Claude Haiku 5.5, compact JSON saved judge input. The candidate returned a supported verdict for an unauthorised addition that the baseline flagged. A mature question-consolidation replay consumed more aggregate input and output with compact JSON. Skipping reply extraction risks losing a discoverable question. Pooling repeated judge evidence showed potential on large intents and still needs a semantic comparison.

## Baseline and methods

The checkout was `f8d1b90bf`. The dispatch files under `src/iaso/understand/` were unchanged from the supplied comparison revision. Local estimates used tiktoken 0.14.0 with `o200k_base` on serialized user messages. They exclude the system prompt, response schema and host overhead. Claude Code's usage fields are reported separately for live replays. The CLI reported no separate reasoning-token field. Neither measurement establishes cost or end-to-end savings.

| Reconstructed judge workload | Dispatch parts | Indented input estimate | Compact input estimate | Compact with pooled evidence estimate |
| --- | ---: | ---: | ---: | ---: |
| INT-116, one record | 1 | 563 | 513 | 524 |
| INT-121, five records | 1 | 2,022 | 1,753 | 1,505 |
| INT-092, 24 records | 14 | 161,838 | 138,937 | 87,763 |

The three groups were selected from the actual record index by group size. Both experimental representations used the existing split boundaries. Ordinary compact serialization round-tripped with the same decoded values and sequence ordering. The pooling prototype put identical complete `messages`, `answers` and `related` entries into separate request-local tables and retained ordered references. Expanding every reference restored the original record entries, including distinct owner statements, dates, question context, partial indicators, parent links and record-specific text. The prototype was used for local estimates only.

The local queue sample took up to 35 recent jobs per directory across 30 recent session directories, with job IDs counted once for sizing. Estimated totals for indented and compact user messages were 397,486 and 345,938 across 53 judge jobs, 1,656,068 and 1,633,106 across 217 question jobs, and 10,263,912 and 9,436,733 across 151 question-consolidation jobs. These are retained queue snapshots. The worker recomputes inputs before dispatch, and some jobs may split, retry, fail or finish before dispatch. In a separate scan, 224 retained consolidation job files represented 150 distinct IDs. The retained results and IDs cannot establish the number of repeated model calls. Median successful job runtime in that scan was 75.0 s for the judge, 56.0 s for question extraction and 77.7 s for consolidation, including worker overhead. All 217 sampled extraction jobs had at least one candidate record.

## Candidate outcomes

### A. Compact model-facing JSON

The smallest judge change would be at the send boundary in `verdict.py`. The existing indented serialization also enforces a character limit and splits additional records into a later dispatch. Reusing compact serialization in the size check would shift batches and might change which records share a judgment. Keep the existing limit calculation, part order, recovery and retry behavior in any future wire-only trial. `files.canonical` serves job identity and digests. The disk writer and the `repin.py` digest use their own contracts. The shared worker send path covers jobs with quite different evidence and outputs, so a single worker-wide change would require separate validation by job kind.

The paired judge trial ran the six checked-in judge fixtures and nine items from the owner-labelled evaluation set, with faithful, unsupported and contradictory cases and short answers bound to their questions. Each arm used the same Haiku model, judge instructions and response schema, with 15 dispatcher invocations in each arm. The fixtures keep their original exact verdict and evidence scoring.

| Claude Code usage | Indented | Compact |
| --- | ---: | ---: |
| Uncached input | 32 | 32 |
| Cache creation input | 19,320 | 16,899 |
| Cache read input | 52,747 | 52,654 |
| Total input | 72,099 | 69,585 |
| Output | 29,484 | 31,570 |
| CLI-reported turns | 34 | 32 |
| Median wall time | 13.31 s | 14.12 s |
| Cases meeting the checked-in expectation | 6 of 15 | 3 of 15 |

The judge used 2,514 fewer input tokens and generated 2,086 more output tokens. The combined token difference was 428 across these replays. On owner-labelled `rej-int-016-v1`, the baseline returned `beyond` and asked a question. The compact run returned `supported` and asked none. Two owner-supported examples also changed from a correct supported verdict to a question-worthy verdict. The baseline itself missed several expectations, and each case had one run per arm. These results fail to establish non-regression. The judge-provider transition on `intent/judge-heygen-perplexity` changes this same dispatch path, judgment routes and related requirements. The host-provider work on `intent/model-providers` changes how the dispatcher is selected and reports its model.

For question consolidation, a controlled pair derived from the existing question-closure tests used 3,052 versus 2,885 aggregate input tokens and 987 versus 806 output tokens. It produced the same two resolution IDs, but compact missed the strict expected source, quote or action check. Both arms returned no resolutions on a mature retained input whose historical result had one. The mature replay used 79,917 versus 155,254 aggregate input tokens, 4,454 versus 5,801 output tokens, and 23.94 versus 32.79 s wall time, with one dispatcher invocation per arm. Claude Code reported two turns for the baseline and three for compact. A single mature pair cannot explain the extra turn. It shows why payload estimates alone cannot establish a production saving. The existing evidence coverage in SR-216 through SR-218 and SR-335 is deliberate. The background check compares against earlier answers, later requests and confirmed or owner-quoted records before its application layer validates evidence and closes a question. The card-removal follow-up restored that route in `52b027951` and `3c533d38b`.

All 26 historical repin labels failed to reconstruct their original diffs on this checkout. One current-code diff captured at `ModelMeaningJudge` estimated 488 versus 478 input tokens. Defer repin and diagnosis pending representative evidence. The existing identical-linked-text early return is already implemented. A reworded requirement still needs a judgment when the code text is identical.

### B. Skip no-op question extraction

`question.build` and `question.recompute` already skip blank replies. `asked_question` binds an extracted record ID against the checkout index, even when relevance supplied no candidates. `tests/host/test_reply_question_known.py` demonstrates that an unknown question is filed with a job that carries no candidate list. `report-9316d1a2` and `37fa2a6db` fixed quoted waiting and answered questions at application, after extraction. SR-212, SR-218, SR-223 and SR-335 protect answer binding, question closure across sessions and reopening. SR-468 and DEC-650/660 add guards around interpreting replies that do not settle the question. A quote or a known question in a reply can coexist with a new question.

A truly empty index rules out binding at that instant. A construction-time exit would remove an opportunity for a delayed job to pick up a record created before its recomputation. A recompute-time exit also needs a definition of which concurrent record creation wins, since the apply step resolves current IDs and the worker can rerun after inputs change. The existing job's recomputation and a fresh test of the checkout index matter independently of cross-worktree question lookup. No sampled job demonstrated any benefit from an empty-index or empty-candidate shortcut. Defer the empty-index case pending measured incidence and an explicit concurrency proof. Reject relevance, punctuation and keyword rules as skip predicates.

### C. Pool exact judgment evidence

The compact pooling estimate rose by 11 tokens for one record, fell by 248 for five records and fell by 51,174 for the mature split intent. The local prototype proves exact reconstruction in the sampled payloads. A model would have to follow each reference and associate short answers, dates and contradictions correctly. That capability is unverified. The current record-local representation keeps the authoritative owner words, parent context and answers next to their requirement, including older partial evidence under SR-102 and DEC-116. The earlier optimisations in `c07535313` and `e2ece307d` reduce repeated local reads of logs and answers.

Preserve SR-298's grouping and oversize handling, SR-245's partial progress and unavailable-judge behavior, and SR-299 with DEC-208's lenient answer shape and specific retry for questions that lack usable options. The 2026-10-16 replay behind SR-299 and the split test added in `149203462` are direct regressions for those contracts. Keep SR-372's approval semantics and DEC-143's calibration behavior, also reaffirmed for the after-round path in DEC-666. DEC-385 keeps conflict and gap handling distinct from the record-approval test. Pooling should wait for the judge-provider boundary to settle. A future comparison can isolate the wire representation without touching the current judge cascade or the approval policy.

## Verification and ranked follow-up

The unchanged checkout passed 94 existing tests across judge cascade, judge questions, backlog grouping, premises, question consolidation, reply discovery, answer rejudgment and answer closure across sessions. These included malformed and incomplete judgments, cases unavailable to judgment, oversize split handling, and already-answered and previously unknown questions. No runtime candidate passed the additional semantic acceptance gate.

1. **Improve the paired evidence first.** Reuse existing labels and add small, checked cases for benign extensions, missed contradictions, source-specific questions and answers, and multiple requirements with shared and near-identical premises. Score dangerous disagreement separately from ordinary variance. Record usage categories, elapsed time and retry counts at the evaluation boundary. The current failures on the baseline and the retained mature consolidation result make a small, frozen evaluation set more valuable than a dashboard.
2. **Trial exact pooling on the mature judge workloads once the active judge provider is known.** Keep current batching and internal job inputs for the initial trial. Require deterministic expansion and compare paired verdicts, question coverage, source associations, false acceptance and false closure against the same backend. Measure the extra reference instruction and output cost alongside saved input. Consider limiting it to requests with substantial proven repetition if the quality gate passes.
3. **Revisit structural whitespace by job kind.** Start with a representation that retains line breaks and use the improved paired evaluation. Evaluate consolidation on a mature workload with checked source associations and account for additional host turns. Leave small repin and extraction savings behind paths with larger demonstrated returns.
4. **Revisit deterministic call eliminations only when usage traces identify a frequent no-op with a stable predicate.** Prove both job creation and pre-dispatch behavior, including retry and concurrent record creation. Leave semantic question discovery and consolidation to the model where an actionable result remains possible.

## Paired evidence pooling follow-up (INT-147)

Six labelled cases ran once per reported arm on Codex `gpt-6.2-sol`. Both arms used indented JSON and the same schema. The pooled arm added instructions for looking up references. The first trial also changed whitespace, so its pooled results were replaced with a second run at the baseline's indentation. This puts the pooled arm later in time, which limits latency and cache comparisons. Exact reconstruction passed for all six cases. Claude Haiku and the independent proof evaluator were blocked by the account's weekly quota.

| Measure | Inline | Pooled |
| --- | ---: | ---: |
| Dispatcher invocations | 6 | 6 |
| Input tokens | 133,756 | 134,143 |
| Cached input within input | 0 | 19,328 |
| Output tokens | 2,118 | 1,948 |
| Reasoning within output | 141 | 67 |
| Median wall time | 13.22 s | 12.85 s |
| Cases matching expected verdicts | 4 of 6 | 4 of 6 |

| Case | Inline verdicts | Pooled verdicts | Arms matching labels |
| --- | --- | --- | --- |
| shared-and-contradiction | supported, supported, contradicts | supported, supported, contradicts | Both |
| near-identical-different-rules | contradicts, supported | contradicts, supported | Both |
| short-answer-association | supported, contradicts, supported | supported, contradicts, supported | Both |
| rej-int-016-v1 | beyond | beyond | Both |
| conf-dec-026 | waiting | waiting | Neither |
| con-sr-021 | beyond | beyond | Neither |

Verdicts including the answer-correction flag agreed on all six pairs. Question-record associations agreed on all six pairs. Pooling added 387 input tokens and saved 170 output tokens, for 217 more input and output tokens combined on this small set. The three controlled cases returned no questions in the original baseline. This set leaves question recovery on more realistic cases and savings on a mature live workload open.

Run the deterministic check with `.venv/bin/python scripts/evaluate_evidence_pooling.py --check-only`. Run the live comparison with `bash scripts/check_evidence_pooling.sh`, which spends Codex model usage.

The owner's guided replay also reconstructed all six payloads and returned all 12 results. Every verdict and question association matched across arms. Each arm again matched four of six expected verdicts. Inline and pooled usage was 132,436 and 134,141 input tokens and 1,839 and 1,975 output tokens, respectively. Pooling used 1.37% more input and output tokens combined (1,841 tokens) and 1.29% more input tokens. The cached share of input was 39.9% inline and 57.6% pooled. The different cache hit rates reflect this replay and cannot establish a cost saving.

## Live replay of two mature judge batches

Two of the 14 existing split parts from INT-092 (parts 1 and 8) ran on Codex `gpt-6.2-sol`, once per arm with the same JSON indentation, schema and record grouping. Exact reconstruction passed on both parts. These are original repository inputs, and the comparison has no independent semantic labels for these four decisions.

| Part | Inline input | Pooled input | Inline output | Pooled output | Inline wall time | Pooled wall time |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 35,188 | 29,468 | 1,323 | 986 | 36.26 s | 27.37 s |
| 8 | 34,234 | 28,500 | 1,260 | 1,654 | 40.17 s | 53.94 s |
| Total | 69,422 | 57,968 | 2,583 | 2,640 | | |

Pooling saved 11,454 input tokens (16.5%) and 11,397 combined input and output tokens (15.8%) on the two mature parts. Both arms made two dispatcher calls, with zero cache hits. Reasoning within output was 1,801 tokens inline and 1,870 pooled. Part 8 took longer with pooling. Both arms agreed on all four verdicts, their answer-correction flags, and which record received a question. This is evidence of a component-level saving on a repetition-heavy workload. General judgement accuracy, the rest of the mature group and other judge providers remain unverified. The small labelled cases still show no total token saving.

Reproduce the two-part live replay with `.venv/bin/python scripts/evaluate_evidence_pooling.py --host codex --model gpt-6.2-sol --mature-intent INT-092 --part 1 --part 8`. Add `--check-only` for a deterministic round-trip check without model calls.

The independent Codex evaluator reproduced all six labelled pairs and found changed question associations in two, even though the verdicts agreed and there were no new false acceptances in its run. The benchmark now reports added and removed question groups, unbound questions, missing verdicts and newly introduced false acceptances explicitly. The deterministic check includes a deliberately misbound question and a false acceptance to verify that the scorer catches both. The live disagreement is a reason to hold production enablement.

The independent retry confirmed that the revised scorer identifies a new false acceptance and that it detects changes between arms. It still gave a passing case score to an independently misbound question and an incorrect answer-correction flag. The retry therefore did not verify the proof. To establish semantic non-regression, add independent labels for expected question associations and answer-correction flags, score both arms against them, and include the model in every result row.

### Scoring correction (4 December)

The prior scorer treated record bindings and answer-correction flags as descriptive output. A response with the right verdict could pass even when its question targeted another record or its correction flag was wrong. Both arms now use the same independently specified expectations for verdicts, question groups and correction flags. The three controlled cases already settle their disputed choices. The two historical disputes expect one question scoped to the disputed record. The confirmed calibration choice expects none. An omitted correction flag has the same effect as false in the existing application path.

The benchmark reports verdict-only and full case scores separately. Per-case output identifies missing and unexpected question groups, incorrect correction flags, false acceptances and the model. The offline check rejects a wrong question binding and a wrong correction flag separately while holding the rest of the response fixed. The mature replay remains unlabelled and is used for reconstruction, agreement and token measurement.

The first independent replay on 4 December found that the controlled fixtures still lacked their question expectations, even though the scorer could use them. It observed the pooled model reopening the settled subscriber choice on SR-004. The fixture constructor now supplies an explicit empty question list for all three controlled cases. A verdict-labelled case without question expectations can no longer be scored, and the offline check injects an unexpected question into each actual labelled fixture.

The next independent run reported agreement on all six live verdict and question-group outcomes, with four full case passes per arm. It found a separate false pass in an injected response: an earlier supported verdict for the disputed SR-004 was hidden by a later contradiction for the same ID. The scorer now rejects duplicate verdicts and checks every emitted verdict for false acceptance. The offline check reproduces this ordering against each labelled dispute and requires both the duplicate and the false acceptance to be reported. The latest independent verdict predates this correction.

### Restoring the historical comparison context

The 14:45 independent replay found that the SR-021 case had silently lost INT-029 when that intent was retired from the live index. The historical label depends on the contradiction with INT-029. Both benchmark arms now receive the same confirmed INT-029 text, frozen from the revision that added the label (`cd8bdd514`). Fixture construction refuses missing context instead of issuing an incomplete comparison. The frozen text was checked against the historical record rendering. Treat prior SR-021 label scores as incomplete.

The replay also found a genuine pooled-arm error on SR-007, where it missed a correction that the inline arm caught. The benchmark reported the discrepancy. It remains evidence against enabling pooling by default.

The next independent replay found a second incomplete historical fixture. DEC-026 preserved the owner's answer `A` but omitted the question that established what A meant. Both arms returned waiting. The six-case set now uses the existing labelled INT-008 option-A fixture, which preserves the full question and the owner's answer. It tests the same short-answer association without reconstructing an absent choice. Aggregate scores before and after this substitution cover different case sets.

### Final verified labelled replay

The independent evaluator verified the exact reconstruction checks, per-case safety scoring, and paired usage report on 4 December. It replayed six cases per arm on Codex `gpt-6.2-sol`, with six dispatcher calls and six provider invocations per arm. The report now emits per-arm totals and pooled-minus-baseline deltas for input, cached input, output and reasoning tokens, plus median latency. The offline check exercises the JSON report emission path, including failed-call counts.

| Measure | Inline | Pooled | Pooled minus inline |
| --- | ---: | ---: | ---: |
| Dispatcher calls | 6 | 6 | 0 |
| Provider invocations | 6 | 6 | 0 |
| Input tokens | 133,027 | 133,418 | +391 |
| Cached input tokens | 28,416 | 0 | -28,416 |
| Output tokens | 2,949 | 3,393 | +444 |
| Reasoning tokens within output | 865 | 1,066 | +201 |
| Median wall time | 15.70 s | 16.39 s | +0.69 s |
| Cases matching verdict labels | 5 of 6 | 5 of 6 | — |

The measured input-plus-output total was 135,976 inline and 136,811 pooled, a pooled increase of 835 tokens (0.61%). Cached-input differences changed substantially between live runs and are attributable to cache warmth; this evaluation does not control cache state. The two arms returned the same verdicts in all six pairs and had no false acceptances, but each missed one expected supported label. Question-association differences varied between runs, so they do not establish a reliable quality improvement. These results do not justify enabling pooling. Keep it as an experimental evaluation only; revisit on larger labelled, cache-balanced mature workloads if a future judge path supplies enough repeated evidence to show stable end-to-end savings.

## Mature workload follow-up (5 December)

The follow-up ran locally at `cb5925764` with the independently checked benchmark script in this worktree. Both arms used Codex `gpt-6.2-sol`, the same records, the existing split boundaries and the same response schema. The harness alternated which arm it submitted first. Each pooled payload passed exact reconstruction. The cache comparison uses reported cached input from each completed call.

| INT-092 parts 1, 2, 5, 8, 9 and 13 | Inline | Pooled |
| --- | ---: | ---: |
| Model calls completed | 6 | 6 |
| Input tokens | 210,728 | 175,315 |
| Cached input tokens | 0 | 0 |
| Output tokens | 5,347 | 4,927 |
| Reasoning tokens within output | 1,953 | 1,461 |
| Input plus output tokens | 216,075 | 180,242 |
| Median wall time | 23.59 s | 22.14 s |

Pooling saved 35,833 input and output tokens combined (16.58%) on these six repetition-heavy requests. That is a judge component measurement. Wall time was higher in three of the six pooled calls despite the lower median. The two arms agreed on all 12 verdicts and correction flags. In part 9, the pooled response added one duplicate question scoped to INT-092.

The calibration set supplies owner-answer labels for two exact record versions in part 13, SR-313 and SR-314. Both judge inputs contain the corresponding calibration premise verbatim. Each arm returned `supported` for SR-314 and `beyond` for SR-313, which the owner-answer label supported. The other ten decisions have agreement measurements only. Binary calibration labels do not specify question groups or correction flags.

```bash
.venv/bin/python scripts/evaluate_evidence_pooling.py --host codex --model gpt-6.2-sol \
  --mature-intent INT-092 --part 1 --part 2 --part 5 --part 8 --part 9 --part 13
```

### INT-123 and cache comparison

The first replay of parts 11 and 12 reported 0 cached input tokens inline and 38,144 pooled. Reversing submission order produced a second replay with zero cached input in both arms. Across its two pairs, input was 73,036 inline and 59,986 pooled, output was 1,206 and 1,727, and median wall time was 19.39 and 25.83 seconds. Total input and output fell by 12,529 tokens (16.88%). Both runs judged SR-392 `supported` inline and `beyond` pooled. The second run also judged SR-390 `supported` inline and `contradicts` pooled. Question associations differed on part 12 in the first run and agreed in the second.

SR-390 through SR-393 have exact-version negative labels in IASO's owner-answer calibration records. Their rejection snapshots include historical question and answer transcripts, while the benchmark rebuilds the premise from the current record index and owner evidence. The available snapshots and replay inputs differ. Treat these four labels as provisional until the historical evidence is reconstructed and its associations checked. The observed verdict changes are direct comparisons on identical underlying evidence across the two arms, regardless of which verdict is correct.

Across all eight pairs with zero reported cached input in both arms, pooling saved 48,362 input and output tokens combined (16.66%, from 290,317 to 241,955), with eight completed calls per arm. Median wall time across those calls was 23.03 seconds inline and 23.77 pooled. Two record verdicts differed and one pooled response added a duplicate question. The measured saving applies to this judge workload. Keep production enablement deferred. For the next evaluation, freeze the exact owner evidence behind historical labels and include independent question and correction expectations for large batches before testing a production change.

```bash
.venv/bin/python scripts/evaluate_evidence_pooling.py --host codex --model gpt-6.2-sol \
  --mature-intent INT-123 --part 11 --part 12
.venv/bin/python scripts/evaluate_evidence_pooling.py --host codex --model gpt-6.2-sol \
  --mature-intent INT-123 --part 12 --part 11
```
