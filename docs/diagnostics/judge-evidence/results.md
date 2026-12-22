# Evidence selection candidate

Status: historical: the measurements of evidence selection when it was built.

The tested product code is `75b521596d1bf104b81642f73728b915ac6dbb25` on `intent/judge-evidence-selection`. The combined checkout at `~/coding/iaso-evidence-integration` pairs it with Stage 2 `53b3fd93f`. The combined test tree is `04e66e9372b2bdd57457533b7d7165d1ec8ed6bc`. Stage 2 and this branch both edit assembly of the same premise in `judge.py`. The combined tree retains Stage 2’s verified-only premise and adds this branch’s separately identified review candidates. Final integration belongs to the landing coordinator.

| Synthetic comparison | Main | Evidence selection |
| --- | ---: | ---: |
| Uncited later directives missing from the judgment input | 4 of 4 | 0 of 4 |
| Irrelevant same-session answer copies across 11 records | 11 | 0 |
| Original question present in decision input | No | Yes |
| Serialized 11-record input | 9,215 chars | 20,138 chars |
| Local median preparation across warm runs | 5–17 ms | 17–24 ms |
| Oversized scenarios returning supported with an intentionally optimistic decision stub | 2 of 2 | 0 of 2 |
| Decision calls per oversized scenario | 2 | 0 |
| Verdict calls per oversized scenario | 0 | 0 |
| Optional model calls for retrieval | 0 | 0 |
| Actual model spend measured | None | None |

The larger input includes complete uncited instructions plus provenance. On the 11-record candidate fixture, the decision stub ran once per record and the verdict stub processed one batch. Paid inference latency, model accuracy on live conflicts and actual approval error rates were outside the synthetic measurement. No optional retrieval model was added.

The synthetic receipt reproduction keeps the 73,908-to-31,971-character difference from removing only the seven repeated receipts. The original question, explicit answer and four documented Windows skips are present. The decision and verdict regression covers the one oversized answer and the many individually relevant answers. A fitting sibling is still judged while the oversized record waits. The candidate makes both dated sources available to the verdict and requests a review question containing the tradeoffs. The stub checks verify the request and the hold. Live quality of the resulting explanation remains unverified.

The latest combined checkout ran 206 tests across answer lineage, historical jobs, judgment, approval, host delivery and worktrees. 201 passed. The same five failures reproduced with Stage 2 alone. All five concern deduplication or suppression of previously answered questions. The five host failures from the earlier combined run did not reproduce on either checkout in the follow-up. The Stage 2 baseline reproduction and receipt check passed separately, four tests total.

IASO's wider covering-test run exposed a standalone regression when an already linked typed answer was also retrieved from the prompt log. The branch now skips the duplicate when the complete typed answer is already in the premise. The partial-answer regression and the new evidence tests passed after that change. Raw owner logs were kept private.

The integration retry test also passed after Stage 2 withdrew the oversized answer. The same record
version was recomputed and could be judged. The accompanying test tree is
`c2fb1ca6b37d3967e76dad61ea4d361f5594d322`. The standalone regression suite passed 201 tests.

The branch merge check reports stale link pins and pending judge questions. The receipt and budget
proof is recorded as shown. The evidence-selection proof and merge readiness remain open. No changes were made to the coordinator’s pending merge.

## Live synthetic sample

Both configured model paths ran on a one-record fixture whose capture omitted a later correction allowing four documented Windows skips. The decision model answered benign on both inputs. Its score fell from 0.996653 on main to 0.939239 with the correction present. The candidate disallows the fast approval path when possible omissions are present. The independent verdict changed from supported on main to contradicts on the candidate.

| Live sample | Main | Evidence selection |
| --- | ---: | ---: |
| Serialized verdict input | 625 chars | 1,060 chars |
| Decision call elapsed | 0.998 s | 1.463 s |
| Decision input tokens | 211 | 401 |
| Decision cost reported | $0.00001899 | $0.00003609 |
| Verdict call elapsed | 9.261 s | 9.363 s |
| Verdict tokens or cost reported | Unreported | Unreported |

This is one sample, with no model-assisted retrieval. The explicit correction yielded a contradiction and no review question. This sample cannot measure the quality of a review question for two instructions without an explicit replacement.

A second live candidate sample supplied a strict no-skips instruction and an allowance for four documented skips, with neither stated as a replacement. The decision model still answered benign. The independent verdict flagged the contradiction and produced one review question. The question mentioned the four skips, offered two options, and referred to the date. This checks a single example. Exact provenance and the quality of the tradeoff explanation still need a review across representative cases.

## Rerun 2026-12-21

Run on head `127929e7c`, which contains Stage 2 (`71bc11a32`), against main `b96937924`. Same fixtures and commands as the README: the four `check_*.py` files. The check files assert main's numbers, so on this branch they fail on exactly the measures that changed. The numbers below come from running them (selection with its final assert swapped for a print).

| Measure | Main | Evidence selection |
| --- | ---: | ---: |
| Uncited later directives missing from the input | 4 of 4 | 0 of 4 |
| Irrelevant same-session answer copies, 11 records | 11 | 0 |
| Original question in decision input | No | Yes |
| Serialized 11-record input | 9,215 chars | 20,138 chars |
| Median preparation, three runs | 5.1-8.3 ms | 6.1-6.5 ms |
| Oversized cases returning supported (optimistic stub) | 2 of 2 | 0 of 2 (both wait) |
| Decision calls per oversized case | 2 | 0 |
| Verdict calls per oversized case | 0 | 0 |
| Receipt reproduction (73,908 to 31,971 chars) | passes | passes |
| Paid model usage | None | None |

Repeated questions: the Stage 2 suppression and dedup tests in `tests/understand` and `tests/capture` all pass (`-n 2`, exit 0, no failures); the five earlier failures no longer occur. Incorrect approvals: none in the synthetic fixtures; both oversized cases wait instead of returning supported. Not measured: live model accuracy and real approval error rates.
