from iaso.hosts.hermes import models


def test_key_read_from_profile_env_when_environment_lacks_it(tmp_path):
    (tmp_path / ".env").write_text('OTHER=1\nOPENROUTER_API_KEY="sk-a\\"b"\n', "utf-8")
    assert models.find_key({"HERMES_HOME": str(tmp_path)}) == 'sk-a"b'
    assert models.find_key({"HERMES_HOME": str(tmp_path), models.KEY_ENV: "env"}) == "env"
    assert models.find_key({"HERMES_HOME": str(tmp_path / "none")}) == ""


def test_dispatcher_does_not_refuse_when_profile_env_has_key(tmp_path, monkeypatch):
    from iaso.understand.dispatch.hermes import HermesCliDelegate

    (tmp_path / ".env").write_text("OPENROUTER_API_KEY=sk-x\n", "utf-8")
    d = HermesCliDelegate({"HERMES_HOME": str(tmp_path), "PATH": ""})
    monkeypatch.setattr(d, "_binary", lambda: "/bin/hermes")
    monkeypatch.setattr(d, "_once", lambda *a, **k: "ok")
    assert d.delegate("p", tools=[], model="x/y:free", timeout_s=5, job_id="j") == "ok"


def test_an_inline_comment_is_not_part_of_an_unquoted_key(tmp_path):
    """batch-ten review: `KEY=abc # note` reads as abc, as the judge's own parser reads it."""
    (tmp_path / ".env").write_text("OPENROUTER_API_KEY=sk-abc # the owner's key\n", "utf-8")
    assert models.find_key({"HERMES_HOME": str(tmp_path)}) == "sk-abc"
