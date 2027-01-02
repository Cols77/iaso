from types import SimpleNamespace

from iaso.understand import judge


def test_judged_record_text_is_not_clipped(monkeypatch):
    long = "x" * (judge.TEXT_WIDTH * 2)
    rec = SimpleNamespace(id="SR-1", hash="h", kind="SR", fields={}, links=())
    core = SimpleNamespace(index=lambda: {}, events=lambda: [])
    monkeypatch.setattr(judge, "record_text", lambda r: long)
    monkeypatch.setattr(judge, "_related", lambda *a: [])
    monkeypatch.setattr(judge.premise, "premise_of",
                        lambda *a, **k: SimpleNamespace(as_input=lambda: {}))
    assert judge.entry_for(core, rec, {})["text"] == long
