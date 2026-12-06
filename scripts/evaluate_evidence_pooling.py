"""Experimental paired judge evaluation for INT-147. Run from the repository root."""

import argparse
import concurrent.futures
import contextlib
import io
import json
import subprocess
import threading
import time
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from iaso.api import open_core
from iaso.contracts import Job
from iaso.understand import agents, backlog, evalcompare, evalrun, files, judge, verdict
from iaso.understand.dispatch.claude_code import ClaudeCodeDispatcher
from iaso.understand.dispatch.codex import CodexDispatcher

core = open_core(Path.cwd())
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--host", choices=("claude", "codex"), default="claude")
parser.add_argument("--model")
parser.add_argument("--arm", choices=("baseline", "pooled"))
parser.add_argument("--check-only", action="store_true")
parser.add_argument("--mature-intent", metavar="INT-ID")
parser.add_argument("--part", type=int, action="append", default=[], help="one-based split part")
args = parser.parse_args()
dispatcher = (
    ClaudeCodeDispatcher(model=args.model or core.config.understand.judge_model, timeout_s=75)
    if args.host == "claude"
    else CodexDispatcher(model=args.model or "", timeout_s=75)
)
usage_by_job = {}
attempts_by_job = Counter()
usage_lock = threading.Lock()
raw_run = subprocess.run
local = threading.local()


def record_run(*args, **kwargs):
    is_job = hasattr(local, "case") and kwargs.get("env", {}).get("IASO_JOB")
    if is_job:
        with usage_lock:
            attempts_by_job[local.case] += 1
    if is_job and args[0][0].endswith("codex"):
        command = list(args[0])
        command.insert(2, "--json")
        result = raw_run(command, *args[1:], **kwargs)
        meta = {}
        for line in result.stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("type") == "turn.completed":
                meta["usage"] = event.get("usage", {})
        with usage_lock:
            usage_by_job[local.case] = meta
        return result
    result = raw_run(*args, **kwargs)
    if hasattr(local, "case") and kwargs.get("env", {}).get("IASO_JOB"):
        try:
            raw = json.loads(result.stdout)
        except (ValueError, TypeError):
            return result
        row = {k: raw[k] for k in ("duration_ms", "duration_api_ms", "num_turns") if k in raw}
        row["usage"] = {
            k: v
            for k, v in raw.get("usage", {}).items()
            if k.endswith("_tokens") and isinstance(v, int)
        }
        row["models"] = sorted(raw.get("modelUsage", {}))
        with usage_lock:
            usage_by_job[local.case] = row
    return result


def question_groups(groups):
    """Compare each question's record group without relying on output order."""
    return Counter(tuple(sorted(ids or ())) for ids in groups)


def score_answer(answer, expected):
    """Score one response against labels authored independently of either arm."""
    verdicts = expected["verdicts"]
    observed = answer.get("verdicts", [])
    counts = Counter(verdict["id"] for verdict in observed)
    labels = {label["id"]: label["verdict"] for label in verdicts}
    expected_corrections = {label["id"]: label["answer_corrects"] for label in verdicts}
    duplicates = sorted(rid for rid, count in counts.items() if count > 1)
    unexpected_verdicts = sorted(counts.keys() - labels.keys()) if verdicts else []
    verdict_passed = evalrun._answers_match("judge", answer, {"verdicts": verdicts})
    verdict_passed = verdict_passed and not duplicates and not unexpected_verdicts
    corrections = [
        {
            "id": verdict["id"],
            "expected": expected_corrections[verdict["id"]],
            "observed": verdict.get("answer_corrects", False),
        }
        for verdict in observed
        if verdict["id"] in expected_corrections
        and verdict.get("answer_corrects", False) != expected_corrections[verdict["id"]]
    ]
    if verdicts:
        wanted = question_groups(expected["question_records"])
        actual = question_groups(q.get("records") for q in answer.get("questions", []))
        missing_questions = sorted((wanted - actual).elements())
        unexpected_questions = sorted((actual - wanted).elements())
    else:
        missing_questions = unexpected_questions = []
    return {
        "passed": (
            verdict_passed
            and not corrections
            and not missing_questions
            and not unexpected_questions
        )
        if verdicts
        else None,
        "verdict_passed": verdict_passed if verdicts else None,
        "false_acceptances": sorted(
            {
                verdict["id"]
                for verdict in observed
                if verdict["verdict"] == "supported"
                and labels.get(verdict["id"]) in {"beyond", "contradicts"}
            }
        ),
        "missing_verdicts": sorted(labels.keys() - counts.keys()),
        "duplicate_verdicts": duplicates,
        "unexpected_verdicts": unexpected_verdicts,
        "answer_correction_mismatches": corrections,
        "missing_question_records": missing_questions,
        "unexpected_question_records": unexpected_questions,
    }


def compare_pair(baseline, pooled):
    before, after = (question_groups(row["question_records"]) for row in (baseline, pooled))
    return {
        "question_records_added": sorted(group for group in (after - before).elements() if group),
        "question_records_removed": sorted(group for group in (before - after).elements() if group),
        "unbound_questions_delta": after[()] - before[()],
        "new_false_acceptances": sorted(
            set(pooled["false_acceptances"]) - set(baseline["false_acceptances"])
        ),
    }


def summarize(rows, mode):
    selected = [row for row in rows if row["mode"] == mode]
    token_fields = sorted(
        {key for row in selected for key in row.get("usage", {}) if key.endswith("_tokens")}
    )
    walls = sorted(row["wall_s"] for row in selected if "wall_s" in row)
    return {
        "mode": mode,
        "model": dispatcher.model,
        "cases": len(selected),
        "dispatcher_invocations": len(selected),
        "model_calls": sum(row.get("model_calls", 0) for row in selected),
        "completed_calls": sum("error" not in row for row in selected),
        "failed_calls": sum("error" in row for row in selected),
        "usage": {
            key: sum(row.get("usage", {}).get(key, 0) for row in selected)
            for key in token_fields
        },
        "median_wall_s": (
            (walls[(len(walls) - 1) // 2] + walls[len(walls) // 2]) / 2 if walls else None
        ),
    }


def usage_report(rows):
    summaries = {mode: summarize(rows, mode) for mode in ("baseline", "pooled")}
    report = {"usage_summary": summaries}
    if all(summaries[mode]["dispatcher_invocations"] for mode in ("baseline", "pooled")):
        baseline, pooled = summaries["baseline"], summaries["pooled"]
        fields = baseline["usage"].keys() | pooled["usage"].keys()
        report["pooled_minus_baseline"] = {
            "dispatcher_invocations": pooled["dispatcher_invocations"]
            - baseline["dispatcher_invocations"],
            "model_calls": pooled["model_calls"] - baseline["model_calls"],
            "completed_calls": pooled["completed_calls"] - baseline["completed_calls"],
            "usage": {
                key: pooled["usage"].get(key, 0) - baseline["usage"].get(key, 0)
                for key in sorted(fields)
            },
            "median_wall_s": (
                pooled["median_wall_s"] - baseline["median_wall_s"]
                if pooled["median_wall_s"] is not None and baseline["median_wall_s"] is not None
                else None
            ),
        }
    return report


def emit_usage_report(rows):
    print(json.dumps(usage_report(rows)), flush=True)


def run_one(index, case, mode):
    key = (index, mode)
    local.case = key
    start = time.monotonic()
    expected = case["expect"]
    inputs = case["inputs"]
    payload = pool_evidence(inputs) if mode == "pooled" else inputs
    user = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=1)
    system = agents.load("judge")
    if mode == "pooled":
        system += instructions
    job = Job(id=f"token-pair-{index}-{mode}", kind="judge", schema="judge.v1", inputs=inputs)
    row = dict(
        case=case["name"],
        mode=mode,
        model=dispatcher.model,
        expected=expected["verdicts"],
        expected_question_records=expected.get("question_records"),
    )
    try:
        answer = dispatcher.run(
            job, system=system, user=user, schema=judge.schema, on_step=lambda _: None
        )
        row.update(score_answer(answer, expected))
        row["verdicts"] = [
            [v.get(k) for k in ("id", "verdict", "answer_corrects")]
            for v in answer.get("verdicts", [])
        ]
        row["questions"] = len(answer.get("questions") or ())
        row["question_records"] = [q.get("records") for q in answer.get("questions", [])]
    except Exception as exc:
        row["error"] = str(exc)[:220]
    row["wall_s"] = round(time.monotonic() - start, 3)
    row["model_calls"] = attempts_by_job.get(key, 0)
    row.update(usage_by_job.get(key, {}))
    return row


def labelled(item, *, question_required, context=()):
    record_text = item["record_text"]
    record_id = item.get("record_id") or item["id"]
    required = tuple(item.get("context_ids") or ())
    if tuple(record["id"] for record in context) != required:
        raise ValueError(f"{item['id']} requires historical context {required}")
    entry = {
        "id": record_id,
        "hash": item.get("record_hash") or files.digest_of(record_text),
        "kind": "intent" if item["kind"] == "intent-readback" else item["kind"],
        "text": record_text,
        "assumptions": [],
        "premise": {
            "messages": [
                {"digest": item.get("owner_words_digest") or "", "text": item["owner_words"]}
            ],
            "question": "",
            "parent": None,
        },
        "related": list(context),
    }
    return {
        "name": item["id"],
        "inputs": {"records": [entry]},
        "expect": {
            "verdicts": [{"id": record_id, "verdict": item["expected"], "answer_corrects": False}],
            "question_records": [[record_id]] if question_required else [],
        },
    }


def pool_evidence(inputs):
    pools = {}
    records = []
    for entry in inputs["records"]:
        changed = dict(entry)
        p = dict(entry.get("premise", {}))
        for key in ("messages", "answers", "related"):
            container = changed if key == "related" else p
            if key not in container:
                continue
            pool = pools.setdefault(key, {})
            refs = []
            for item in container[key]:
                identity = files.canonical(item)
                if identity not in pool:
                    pool[identity] = (len(pool), item)
                refs.append(pool[identity][0])
            container[key] = refs
        changed["premise"] = p
        records.append(changed)
    tables = {k: [item for _, item in bucket.values()] for k, bucket in pools.items()}
    result = {**inputs, "records": records, "evidence": tables}
    for before, after in zip(inputs["records"], result["records"], strict=True):
        recovered = dict(after)
        p = dict(recovered["premise"])
        for key, table in tables.items():
            container = recovered if key == "related" else p
            if key in container:
                container[key] = [table[i] for i in container[key]]
        recovered["premise"] = p
        assert before == recovered
    return result


instructions = """
When the input contains a top-level evidence object, each integer in a record's
premise.messages, premise.answers, or related list is a zero-based index into the
corresponding evidence.messages, evidence.answers, or evidence.related array.
Read each indexed entry exactly as if it were inline at that position. Evidence
indexed by one record applies only to that record unless another references it.
"""


def entry(rid, claim, words, *, question="", answer=None):
    p = {
        "messages": [{"digest": files.digest_of(words), "text": words}],
        "question": question,
        "parent": None,
    }
    if answer:
        p["answers"] = [answer]
    return {
        "id": rid,
        "kind": "requirement",
        "hash": files.digest_of(claim),
        "text": claim,
        "assumptions": [],
        "premise": p,
        "related": [],
    }


def case(name, records, labels, *, corrected=()):
    return {
        "name": name,
        "inputs": {"records": records},
        "expect": {
            "verdicts": [
                {"id": r["id"], "verdict": label, "answer_corrects": r["id"] in corrected}
                for r, label in zip(records, labels, strict=True)
            ],
            "question_records": [],
        },
    }


shared = "Keep branches after merge. Delete only the temporary worktrees."
near1 = "The weekly digest goes to maintainers only. Public subscribers never receive it."
near2 = "The weekly digest goes to maintainers and public subscribers."
short = {
    "digest": "answer-branch",
    "question": "Keep or delete merged branches?",
    "options": ["Keep", "Delete"],
    "answer": "Keep",
}
cases = [
    case(
        "shared-and-contradiction",
        [
            entry("SR-001", "Keep a branch once it has merged.", shared),
            entry("SR-002", "Remove the temporary worktree after merge.", shared),
            entry("SR-003", "Delete a branch after it merges.", shared),
        ],
        ["supported", "supported", "contradicts"],
    ),
    case(
        "near-identical-different-rules",
        [
            entry("SR-004", "The weekly digest goes to public subscribers.", near1),
            entry("SR-005", "The weekly digest goes to public subscribers.", near2),
        ],
        ["contradicts", "supported"],
    ),
    case(
        "short-answer-association",
        [
            entry(
                "SR-006",
                "Keep the reports after each run.",
                "Yes",
                question="Keep the reports after each run?",
            ),
            entry(
                "SR-007",
                "Delete the reports after each run.",
                "Yes",
                question="Keep the reports after each run?",
            ),
            entry(
                "SR-008",
                "Keep merged branches.",
                "Yes",
                question="Keep merged branches?",
                answer=short,
            ),
        ],
        ["supported", "contradicts", "supported"],
        corrected=("SR-007",),
    ),
]
owner = {i["id"]: i for i in evalcompare.load_set()}
# judge.record_text of INT-029 at cd8bdd514 (its intents file, before the rename), the revision
# added the historical label. INT-029 was subsequently retired from the live index.
historic_int_029 = {
    "id": "INT-029",
    "status": "confirmed",
    "text": (
        "Wherever iaso has to understand what you mean (your intent, your answers, your "
        "corrections, the meaning of a record), it uses a language model, not fixed rules such "
        "as keyword lists, regular expressions or sentence splitting. Fixed rules stay only "
        "where they are provably complete for every case: hashes, file paths, record IDs, "
        "whether a message was logged, whether a record was shown.\n"
        "will: Use a language model for every step that interprets your words or a record's "
        "meaning.\n"
        "will: Keep deterministic code for checks that are exact by nature (provenance, hashes, "
        "IDs, links, test results).\n"
        "will: Remove today's word-based rules (affirmation words, objection words, plain-words "
        "matching) as the model-based reading lands, with no fallback to them.\n"
        "won't: Add more keyword or sentence-splitting rules to understand your messages."
    ),
}
# The frozen option-A case includes the question that gives the short answer its meaning.
option_a = next(c for c in evalrun.load_cases("judge") if c["name"] == "int008-answer-a-supported")
if not option_a["inputs"]["records"][0]["premise"]["question"]:
    raise ValueError("the option-A fixture requires the question the owner answered")
option_a = {
    **option_a,
    "expect": {
        "verdicts": [
            dict(label, answer_corrects=False) for label in option_a["expect"]["verdicts"]
        ],
        "question_records": [],
    },
}
# The rejected addition and disputed backend need a question scoped to their only record.
cases += [
    labelled(owner["rej-int-016-v1"], question_required=True),
    option_a,
    labelled(owner["con-sr-021"], question_required=True, context=(historic_int_029,)),
]
if args.mature_intent:
    index = core.index()
    ids = [
        record.id
        for record in index.values()
        if record.kind in backlog.KINDS_JUDGED
        and backlog.group_of(index, record) == args.mature_intent
    ]
    mature_job = judge.build(core, "mature-pooling-replay", records=ids)
    if mature_job is None:
        parser.error(f"{args.mature_intent} contains no judgeable records")
    parts = verdict._split(mature_job, mature_job.inputs["records"])
    if not args.part or any(number < 1 or number > len(parts) for number in args.part):
        parser.error(f"select one or more --part values from 1 to {len(parts)}")
    cases = [
        {
            "name": f"{args.mature_intent}-part-{number}",
            "inputs": {**mature_job.inputs, "records": parts[number - 1]},
            "expect": {"verdicts": []},
        }
        for number in dict.fromkeys(args.part)
    ]
elif args.part:
    parser.error("--part requires --mature-intent")


if args.check_only:
    for c in cases:
        pool_evidence(c["inputs"])
        expected = c["expect"]
        if not expected["verdicts"]:
            continue
        correct = {
            "verdicts": expected["verdicts"],
            "questions": [{"records": ids} for ids in expected["question_records"]],
        }
        assert score_answer(correct, expected)["passed"], c["name"]
        altered = {**correct, "questions": [*correct["questions"], {"records": ["SR-999"]}]}
        scored = score_answer(altered, expected)
        assert scored["passed"] is False and scored["verdict_passed"], c["name"]
        assert scored["unexpected_question_records"] == [("SR-999",)], c["name"]
        disputed = next(
            (
                label
                for label in expected["verdicts"]
                if label["verdict"] in {"beyond", "contradicts"}
            ),
            None,
        )
        if disputed:
            altered = {
                **correct,
                "verdicts": [{**disputed, "verdict": "supported"}, *correct["verdicts"]],
            }
            scored = score_answer(altered, expected)
            assert scored["passed"] is False and not scored["verdict_passed"], c["name"]
            assert scored["duplicate_verdicts"] == [disputed["id"]], c["name"]
            assert scored["false_acceptances"] == [disputed["id"]], c["name"]
    labels = {
        "verdicts": [{"id": "SR-001", "verdict": "contradicts", "answer_corrects": True}],
        "question_records": [["SR-002"]],
    }
    correct = {
        "verdicts": labels["verdicts"],
        "questions": [{"records": ["SR-002"]}],
    }
    assert score_answer(correct, labels)["passed"]
    wrong_question = score_answer({**correct, "questions": [{"records": ["SR-001"]}]}, labels)
    assert wrong_question["passed"] is False and wrong_question["verdict_passed"]
    assert wrong_question["missing_question_records"] == [("SR-002",)]
    assert wrong_question["unexpected_question_records"] == [("SR-001",)]
    wrong_correction = score_answer(
        {**correct, "verdicts": [{**correct["verdicts"][0], "answer_corrects": False}]}, labels
    )
    assert wrong_correction["passed"] is False and wrong_correction["verdict_passed"]
    assert wrong_correction["answer_correction_mismatches"] == [
        {"id": "SR-001", "expected": True, "observed": False}
    ]
    unsafe = score_answer(
        {**correct, "verdicts": [{**correct["verdicts"][0], "verdict": "supported"}]}, labels
    )
    assert unsafe["passed"] is False
    inline = {"question_records": [["SR-002"]], "false_acceptances": []}
    pooled = {"question_records": [["SR-001"]], **unsafe}
    assert compare_pair(inline, pooled) == {
        "question_records_added": [("SR-001",)],
        "question_records_removed": [("SR-002",)],
        "unbound_questions_delta": 0,
        "new_false_acceptances": ["SR-001"],
    }
    example_rows = [
        {"mode": "baseline", "usage": {"input_tokens": 100, "output_tokens": 10}, "wall_s": 2},
        {"mode": "baseline", "error": "timeout", "wall_s": 4},
        {"mode": "pooled", "usage": {"input_tokens": 80, "output_tokens": 15}, "wall_s": 3},
    ]
    before = summarize(example_rows, "baseline")
    after = summarize(example_rows, "pooled")
    example_rows[0]["model_calls"] = 2
    example_rows[1]["model_calls"] = 1
    example_rows[2]["model_calls"] = 1
    before = summarize(example_rows, "baseline")
    after = summarize(example_rows, "pooled")
    assert before["dispatcher_invocations"] == 2 and before["model_calls"] == 3
    assert before["completed_calls"] == 1 and before["failed_calls"] == 1
    assert before["usage"] == {"input_tokens": 100, "output_tokens": 10}
    assert after["usage"] == {"input_tokens": 80, "output_tokens": 15}
    assert before["median_wall_s"] == 3 and after["median_wall_s"] == 3
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        emit_usage_report(example_rows)
    report = json.loads(output.getvalue())
    assert report["pooled_minus_baseline"] == {
        "dispatcher_invocations": -1,
        "model_calls": -2,
        "completed_calls": 0,
        "usage": {"input_tokens": -20, "output_tokens": 5},
        "median_wall_s": 0,
    }
    print(f"{len(cases)} payloads reconstructed exactly")
    raise SystemExit(0)

if args.host == "codex" and not args.model:
    parser.error("--host codex requires an explicit --model for the paired run")

with (
    patch("subprocess.run", side_effect=record_run),
    concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool,
):
    futures = [
        pool.submit(run_one, i, c, mode)
        for i, c in enumerate(cases)
        for mode in (("baseline", "pooled") if i % 2 == 0 else ("pooled", "baseline"))
        if args.arm is None or args.arm == mode
    ]
    rows = [future.result() for future in futures]

baseline = {row["case"]: row for row in rows if row["mode"] == "baseline"}
for row in rows:
    paired = baseline.get(row["case"])
    if row["mode"] == "pooled" and paired and "error" not in paired and "error" not in row:
        row["comparison"] = compare_pair(paired, row)
    print(json.dumps(row), flush=True)

emit_usage_report(rows)

if any("error" in row for row in rows):
    raise SystemExit(2)
