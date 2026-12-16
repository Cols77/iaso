from understand.test_judge_job import SESSION, intent_text, log_prompt, requirement_text

from iaso.api import open_core
from iaso.understand import judge, verdict


def test_receipts(repo, write_record):
    msg = "Allow four documented Windows skips."
    digest = log_prompt(repo, msg)
    write_record(repo, intent_text(1, msg, msg, prompt=digest, question="Which skips?"))
    ids = [f"SR-{i:03d}" for i in range(1, 12)]
    for i in range(1, 12):
        write_record(repo, requirement_text(i, "Windows", msg, intent=1))
    core = open_core(repo)
    records = [dict(id=i, hash=core.index()[i].hash) for i in ids]

    def append(question, answer, **kw):
        core.log_append(
            "events",
            "question-answer",
            dict(session=SESSION, via="question-tool", question=question, answer=answer, **kw),
        )

    append("How many?", "Four", asked=dict(records=records))
    for i in range(7):
        append(f"Proof {i}?" + "x" * 5812, "Yes", proof={"record": ids[i]})
    core2 = open_core(repo)
    job = judge.build(core2, SESSION, records=ids)
    receipts = [
        dict(digest=e.digest, question=e.payload["question"], answer="Yes", options=[])
        for e in core2.events()
        if e.payload.get("proof")
    ]
    assert len(receipts) == 7

    def length(entry):
        return len(verdict._dump({"records": [verdict._fitted(job, entry)]}))

    for entry in job.inputs["records"]:
        assert [a["answer"] for a in entry["premise"]["answers"]] == ["Four"]
        assert msg in verdict._dump(entry)
        entry["text"] += "z" * (31971 - length(entry))
        assert length(entry) == 31971
        entry["premise"]["answers"].extend(dict(r) for r in receipts)
        assert length(entry) == 73908
