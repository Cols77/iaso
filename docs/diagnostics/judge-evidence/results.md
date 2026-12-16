# Evidence selection candidate

The code candidate is `548a9a03dcc3b1e4b3aee93da867466196e99981` on `intent/judge-evidence-selection`. The combined checkout at `/home/colin/coding/iaso-evidence-integration` pairs it with Stage 2 `182c6480b`. The combined test tree is `498ed4573ed220ff888f018a36d4780303ed3f32`. Stage 2 and this branch both edit assembly of the same premise in `judge.py`. The combined tree retains Stage 2’s verified-only premise and adds this branch’s separately identified review candidates. Final integration belongs to the landing coordinator.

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

The combined checkout ran 199 tests across answer lineage, historical jobs, judgment, approval, host delivery and worktrees. 189 passed. The same ten failures reproduce with Stage 2 code alone. Five concern host delivery fields or matching reworded questions. Five concern deduplication and suppression of previously answered questions. The failures are an integration hold because the owner explicitly retained those protections. The Stage 2 reproduction and receipt check passed separately, four tests total. Raw owner logs were kept private.

The branch merge check reports stale link pins. Proof and approval for merge readiness remain open. No changes were made to the coordinator’s pending merge.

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
