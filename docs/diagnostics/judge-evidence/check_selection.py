import time
from statistics import median

from understand.test_judge_job import SESSION, intent_text, log_prompt, requirement_text

from iaso.api import open_core
from iaso.understand import judge, verdict


def test_selection(repo, write_record):
    msg = "Run the Windows suite without skips"
    digest = log_prompt(repo, msg)
    write_record(repo, intent_text(1, msg, msg, prompt=digest, question="Which Windows checks?"))
    for i in range(1, 12):
        write_record(repo, requirement_text(i, "Windows", msg, intent=1))
    core = open_core(repo)
    ids = [f"SR-{i:03d}" for i in range(1, 12)]
    for i in range(7):
        core.log_append(
            "events",
            "question-answer",
            dict(
                session=SESSION,
                via="question-tool",
                question=f"Proof {i}?" + "x" * 5700,
                answer="yes",
                proof={"record": ids[i]},
            ),
        )
    core.log_append(
        "events",
        "question-answer",
        dict(session=SESSION, via="question-tool", question="Which wallpaper?", answer="Blue"),
    )
    exceptions = [
        "Except for four documented Windows skips.",
        "Correction: do not run Windows on Friday.",
        "Also include Windows ARM.",
        "Never require the Windows suite on holidays.",
    ]
    for i, text in enumerate(exceptions):
        log_prompt(repo, text, at=f"2026-10-06T11:0{i}:00Z")
    core = open_core(repo)
    times = []
    for _ in range(11):
        start = time.perf_counter()
        job = judge.build(core, SESSION, records=ids)
        data = verdict._dump(job.inputs)
        times.append(time.perf_counter() - start)
    entries = job.inputs["records"]
    missed = sum(instruction not in data for instruction in exceptions)
    irrelevant = data.count("Which wallpaper?")
    receipts = data.count("Proof ")
    has_question = "Which Windows checks?" in verdict._premise_text(entries[0])
    assert (len(data), missed, irrelevant, receipts, has_question) == (9215, 4, 11, 0, False)
    print(f"Median preparation {1000 * median(times):.3f} ms")
