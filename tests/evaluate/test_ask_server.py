"""DEC-407, SR-345: the stand-in question tool of the headless benchmark agent. The scripted
owner answers each question from the hidden brief, and the result has AskUserQuestion's shape."""

from __future__ import annotations

import io
import json

import pytest

from iaso.evaluate import ask_server
from iaso.hosts.claude_code import ask_gate

QUESTIONS = [{"question": "Cache the pages or not?", "header": "Cache",
              "options": [{"label": "yes", "description": "faster"}, {"label": "no"}],
              "multiSelect": False}]
CONFIG = {"brief": "the owner wants caching", "request": "make pages faster",
          "owner_model": "haiku"}


class Owner:
    """Records what it is asked; answers 'yes'."""

    def __init__(self, answer="yes"):
        self.seen, self.reply = [], answer

    def answer(self, brief, request, reply, options=()):
        self.seen.append((brief, request, reply))
        self.options = list(options)
        return {"asks": True, "answer": self.reply}


def rpc(owner, *messages):
    out = io.StringIO()
    stdin = io.StringIO("".join(json.dumps(m) + "\n" for m in messages))
    assert ask_server.serve(ask_server.AskServer(CONFIG, owner), stdin, out) == 0
    return [json.loads(line) for line in out.getvalue().splitlines()]


def call(questions):
    return {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": ask_gate.STAND_IN_NAME, "arguments": {"questions": questions}}}


@pytest.mark.sr("SR-345")
def test_the_server_lists_one_tool_named_for_the_hooks():
    """The full name the hooks match is mcp__<server>__<tool> of the one tool listed."""
    init, listed = rpc(Owner(), {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                       {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert init["result"]["serverInfo"]["name"] == ask_gate.STAND_IN_SERVER
    (tool,) = listed["result"]["tools"]
    assert f"mcp__{ask_gate.STAND_IN_SERVER}__{tool['name']}" == ask_gate.STAND_IN_TOOL
    assert tool["inputSchema"]["required"] == ["questions"]


@pytest.mark.sr("SR-345")
def test_the_scripted_owner_answers_each_question_in_askuserquestions_shape():
    owner = Owner("yes")
    (got,) = rpc(owner, call(QUESTIONS))
    data = got["result"]["structuredContent"]
    assert data == {"questions": QUESTIONS, "answers": {"Cache the pages or not?": "yes"}}
    assert json.loads(got["result"]["content"][1]["text"]) == data
    assert 'User has answered your questions: "Cache the pages or not?"="yes"' in \
        got["result"]["content"][0]["text"]
    brief, request, shown = owner.seen[0]
    assert (brief, request) == (CONFIG["brief"], CONFIG["request"])
    assert shown == "Cache the pages or not?\n- yes: faster\n- no"


@pytest.mark.sr("SR-345")
def test_an_owner_with_nothing_to_say_still_answers():
    """A silent scripted owner (its model unavailable) never leaves the agent waiting."""
    (got,) = rpc(Owner(""), call(QUESTIONS))
    assert got["result"]["structuredContent"]["answers"] == {
        "Cache the pages or not?": ask_server.NO_ANSWER}


@pytest.mark.sr("SR-345")
def test_a_call_without_questions_is_refused():
    (got,) = rpc(Owner(), call("not a list"))
    assert got["error"]["code"] == ask_server.INVALID_PARAMS


PROOF = [{"question": "Did you see it working?", "header": "Proof",
          "options": [{"label": "Yes, I saw it working", "description": "you watched it"},
                      {"label": "No, not yet"}], "multiSelect": False}]


class Picker(Owner):
    """An owner that names the option it picks beside its own sentence."""

    def __init__(self, pick, answer="Yes, I watched it run and it worked."):
        super().__init__(answer)
        self.pick = pick

    def answer(self, brief, request, reply, options=()):
        return {**super().answer(brief, request, reply, options), "pick": self.pick}


@pytest.mark.sr("SR-345")
def test_the_scripted_owner_answers_with_an_option_label_as_the_question_tool_does():
    """report-94743b6f: the owner's free sentence was returned as the answer, so the
    question-answer hook never saw the proof question's label and recorded no approval."""
    owner = Picker("Yes, I saw it working")
    (got,) = rpc(owner, call(PROOF))
    assert owner.options == ["Yes, I saw it working", "No, not yet"]
    assert got["result"]["structuredContent"]["answers"] == {
        "Did you see it working?": "Yes, I saw it working"}


@pytest.mark.sr("SR-345")
def test_a_reply_that_is_a_label_but_for_case_and_a_full_stop_becomes_the_label():
    (got,) = rpc(Owner("yes, i saw it working."), call(PROOF))
    assert got["result"]["structuredContent"]["answers"] == {
        "Did you see it working?": "Yes, I saw it working"}


@pytest.mark.sr("SR-345")
def test_an_owner_whose_words_fit_no_option_keeps_its_own_words():
    """The question tool's "Other": no label fits, the sentence stands; a pick that is no
    shown label is not trusted."""
    for pick in ("", "Maybe"):
        (got,) = rpc(Picker(pick, "Only on the staging box."), call(PROOF))
        assert got["result"]["structuredContent"]["answers"] == {
            "Did you see it working?": "Only on the staging box."}


@pytest.mark.sr("SR-345")
def test_a_multi_select_question_is_not_collapsed_to_one_label():
    owner = Picker("Yes, I saw it working", "Both of those.")
    (got,) = rpc(owner, call([{**PROOF[0], "multiSelect": True}]))
    assert owner.options == []


@pytest.mark.sr("SR-345")
def test_a_conditional_answer_worded_as_a_label_is_not_that_label():
    class Hedging(Owner):
        def answer(self, brief, request, reply, options=()):
            return {**super().answer(brief, request, reply, options), "pick": "",
                    "conditional": True}

    (got,) = rpc(Hedging("Yes, I saw it working"), call(PROOF))
    answer = got["result"]["structuredContent"]["answers"]["Did you see it working?"]
    assert answer != "Yes, I saw it working" and "condition" in answer


@pytest.mark.sr("SR-346")
def test_the_run_reads_back_each_question_and_its_answer(tmp_path):
    from iaso.evaluate import run

    server = ask_server.AskServer(CONFIG, Owner("yes"), tmp_path / ask_server.ASKED)
    assert run._asked(tmp_path) == []
    server.handle(call(QUESTIONS))
    server.handle(call(QUESTIONS))
    (first, second) = run._asked(tmp_path)
    assert first == second == {"question": "Cache the pages or not?\n- yes: faster\n- no",
                               "answer": "yes"}


@pytest.mark.sr("SR-345")
@pytest.mark.parametrize("options", [[], [{"label": "yes"}], None])
def test_a_question_without_two_options_is_sent_back_and_not_asked(options):
    """Seven questions of a Codex run had none: it does not check the tool's schema itself."""
    owner, bare = Owner(), {"question": "Who is it for?", "options": options}
    (got,) = rpc(owner, call([*QUESTIONS, bare]))
    assert got["result"]["isError"] and "structuredContent" not in got["result"]
    assert "Who is it for?" in got["result"]["content"][0]["text"] and owner.seen == []
