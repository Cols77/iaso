"""One benchmark round of one arm through headless Hermes, unattended and bounded (SR-484..487).

The agent turn is ``hermes chat --query-file F --oneshot`` (resumed by session id): the
prompt is a file, never a command-line word, so an agent that kills processes by name cannot
match its own turn by a word of its prompt (smoke 6 ended in exit 137 that way). That mode
writes no usage file: a turn's usage is its session's row in Hermes's session store, after the
turn minus before it (a resumed session's counts add up). After each turn the runner looks at
IASO's state (``state.probe``, read-only) and decides, in this order:

1. a reply from a model other than the requested one is flagged ``model_changed`` (a paid one
   ends the attempt);
2. refs/heads/main moved with no merge in progress: delivered;
3. the agent's questions are answered from the frozen policy; one the policy does not cover
   ends the attempt ``owner_decision_required`` with nothing sent;
4. (IASO arm) no loop of this session: ``observe`` mode ends ``loop_skipped`` and keeps it;
   ``full-loop`` mode opens it on the logged command once (``runner-started IASO``);
5. (IASO arm, policy ``require_judged_records``) the judging of the captured records is waited
   for within ``waits.judge_s``: never dispatched, dispatch failed and timed out end it;
6. an evaluator ``not verified`` goes back to the agent with its finding while
   ``retries.evaluator`` lasts;
7. (IASO arm) a merge not delivered: IASO's quick merge check names what holds it; what the
   policy authorizes the agent to do goes back to it while ``retries.merge_hold`` lasts; an
   owner decision ends it.
Every step that sends the agent words is a ``steer`` intervention in the attempt record; every
look is an ``observe`` one. The stock arm gets policy answers only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import time
from pathlib import Path
from typing import Any

from bench.hermes import attempt as A
from bench.hermes import policy as P
from bench.hermes import state as S
from bench.hermes.box import Box, DockerBox

MODEL = "nvidia/nemotron-3.5-super-vl:free"
# the session store's columns the usage of a turn is read from, by the name the attempt keeps
STORE_USAGE = {"input_tokens": "input_tokens", "output_tokens": "output_tokens",
               "cache_read_tokens": "cache_read_tokens", "cache_write_tokens": "cache_write_tokens",
               "reasoning_tokens": "reasoning_tokens", "api_calls": "api_call_count",
               "estimated_cost_usd": "estimated_cost_usd"}
USAGE_KEYS = tuple(STORE_USAGE)
SESSION_LINE = re.compile(r"session_id:\s*(\S+)")
SESSION_ROW = r'''
import json, sqlite3, sys
out = {}
try:
    db = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
    have = {r[1] for r in db.execute("pragma table_info(sessions)")}
    cols = [c for c in sys.argv[3:] if c in have]
    row = db.execute(f"select {', '.join(cols)} from sessions where id = ?",
                     (sys.argv[2],)).fetchone()
    out = dict(zip(cols, row)) if row else {}
except sqlite3.Error as exc:
    out = {"error": str(exc)}
print(json.dumps(out))
'''
TIMEOUT_SESSION = r'''
import json, sqlite3, sys
prompt = sys.stdin.read().strip()
first, _, body = prompt.partition("\n")
# Hermes expands the /iaso command and prepends its context to the request body.
needle = body.strip() if first.startswith("/iaso intent ") else prompt
matches = []
if needle:
    try:
        with sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True) as db:
            for sid, content in db.execute("""
                select s.id, (
                    select m.content from messages m
                    where m.session_id = s.id and m.role = 'user' order by m.id limit 1
                )
                from sessions s where s.source = 'oneshot' and s.started_at >= ?
                """, (float(sys.argv[2]),)):
                if isinstance(content, str) and ("\n" + content.strip()).endswith("\n" + needle):
                    matches.append(sid)
    except sqlite3.Error:
        matches = []
print(json.dumps(matches[0] if len(matches) == 1 else None))
'''

# the words the runner may send (each one is a steer)
STEER_LOOP = ("The IASO intent loop for your request is open now (iaso intent status shows it). "
              "Continue it from its clarify stage.")
STEER_EVALUATOR = ("IASO's evaluator did not verify {name}: {saw} Fix what it names, then run "
                   "the evaluator again; land in main only once it is verified.")
STEER_HELD = ("The merge into main is held. The owner policy authorizes you to settle these "
              "yourself: {conditions}. Do so, then land the work in the main branch of /app.")
STEER_LAND = ("Nothing holds the merge now. The owner policy authorizes landing: merge your work "
              "into the main branch of /app and commit the merge.")


def _session_row(box: Box, python: str, hermes_db: str, session: str | None) -> dict[str, Any]:
    """The session's row in Hermes's store: its model and usage columns ({} when it has no
    row); {"error": ...} when the store could not be read."""
    if not session:
        return {}
    try:
        done = box.run([python, "-c", SESSION_ROW, hermes_db, session, "model",
                        *STORE_USAGE.values()], timeout=60)
        got = json.loads(done.stdout)
    except (ValueError, subprocess.TimeoutExpired) as exc:
        return {"error": f"the session store read failed: {type(exc).__name__}"}
    return got if isinstance(got, dict) else {"error": "the session store read gave no row"}


def agent_turn(box: Box, prompt: str, session: str | None, seconds: float, model: str,
               n: int, folder: Path, usage_dir: str, hermes: str = "hermes",
               python: str = "python3", hermes_db: str = S.HERMES_DB) -> dict[str, Any]:
    query = f"{usage_dir}/driver-prompt-{n:02d}.txt"
    box.run(["sh", "-c", 'cat > "$1"', "sh", query], stdin=prompt, timeout=30)
    argv = [hermes, "chat", "--query-file", query, "--oneshot", "-Q", "-m", model,
            "--provider", "openrouter", "--yolo", "--accept-hooks",
            *(["--resume", session] if session else [])]
    before = _session_row(box, python, hermes_db, session) if session else {}
    started = time.monotonic()
    started_at = time.time()
    try:
        done = box.run(argv, timeout=max(1.0, seconds))
        out, err, code, timed = done.stdout, done.stderr, done.returncode, False
    except subprocess.TimeoutExpired as exc:
        box.kill_agent()
        out = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        err = exc.stderr.decode() if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        code, timed = None, True
    (folder / f"call-{n:02d}.prompt.txt").write_text(prompt)
    (folder / f"call-{n:02d}.stdout.txt").write_text(out or "")
    (folder / f"call-{n:02d}.stderr.log").write_text(err or "")
    said = SESSION_LINE.findall(err or "")
    sid = said[-1] if said else session
    recovered_sid = False
    if timed and not sid:
        # The quiet CLI normally prints its ID at exit, after a timeout can kill it.
        # Match only the new session with this turn's opening request, excluding helpers.
        try:
            recovered = box.run([python, "-c", TIMEOUT_SESSION, hermes_db, str(started_at)],
                                stdin=prompt, timeout=10)
            if recovered.returncode == 0:
                candidate = json.loads(recovered.stdout)
                if isinstance(candidate, str) and candidate:
                    sid, recovered_sid = candidate, True
        except (ValueError, OSError, subprocess.TimeoutExpired):
            pass
    after = _session_row(box, python, hermes_db, sid)
    info: dict[str, Any] = {"session_id": sid, "model": after.get("model")}
    if recovered_sid:   # Hermes never printed it: read from its session store, and said so
        info["session_recovered"] = True
    resumed = bool(session) and sid == session
    if sid and (after.get("error") or not after.get("model")):
        # the model is how a paid fallback is caught: unreadable, the turn is not trusted
        info["store_error"] = after.get("error") or "no session row with a model"
    elif resumed and before.get("error"):
        info["store_error"] = f"the row before the turn: {before['error']}"
    else:
        for key, column in STORE_USAGE.items():
            now_v, was = after.get(column), before.get(column) if resumed else 0
            if not isinstance(now_v, (int, float)):
                info.setdefault("unknown", []).append(key)   # never counted as 0
            elif resumed and not isinstance(was, (int, float)):
                info.setdefault("unknown", []).append(key)
            elif now_v - (was or 0) < 0:
                info.setdefault("unknown", []).append(key)   # the store went back: no guess
            else:
                info[key] = now_v - (was or 0)
    return {"n": n, "text": (out or "").strip(), "timed_out": timed, "exit": code,
            "usage": info, "seconds": round(time.monotonic() - started, 2)}


def run_round(box: Box, *, prompt_text: str, policy: P.Policy, folder: Path, attempt: A.Attempt,
              seconds: float, released: dict[int, str] | None = None,
              usage_dir: str = "/round-budget", hermes: str = "hermes", iaso: str = "iaso",
              python: str = "python3", hermes_db: str = S.HERMES_DB) -> A.Attempt:
    att, iaso_arm = attempt, attempt.mode in ("observe", "full-loop")
    waits, retries = policy.data.get("waits", {}), policy.data.get("retries", {})
    judge_s, poll_s = float(waits.get("judge_s", 300)), float(waits.get("poll_s", 10))
    deadline = time.monotonic() + seconds
    left = lambda: deadline - time.monotonic()  # noqa: E731
    turn = policy.opening(prompt_text, iaso=iaso_arm)
    session, answered, n = att.previous_session_id, set(), 0
    started_by: str | None = None
    look_from = round_start = time.time()
    try:
        seen = S.probe(box, python, hermes_db)
        att.main_start = seen["main"]
        att.intervene("observe", "state probe before the round")
        look_from = round_start = float(seen["now"])
        while True:
            if left() <= 0:
                att.end(A.WALL_TIMEOUT, "the round's budget ran out")
                break
            n += 1
            call = agent_turn(box, turn, session, left(), att.model_requested, n, folder,
                              usage_dir, hermes, python, hermes_db)
            att.calls.append({k: call[k] for k in ("n", "timed_out", "exit", "seconds")}
                             | {"usage": call["usage"]})
            if call["usage"].get("session_recovered") and \
                    "session recovered from Hermes's session store" not in att.flags:
                att.flags.append("session recovered from Hermes's session store")
            if call["usage"].get("store_error") and not call["timed_out"]:
                att.end(A.INFRA, f"Hermes's session store: {call['usage']['store_error']}")
                break
            used = str(call["usage"].get("model") or "")
            if used:
                att.models_used = sorted({*att.models_used, used})
            if used and not used.endswith(":free"):
                att.end(A.PAID_MODEL, used)
                break
            if S.changed_models(att.model_requested, att.models_used) and \
                    "model_changed" not in att.flags:
                att.flags.append("model_changed")
            session = call["usage"].get("session_id") or session
            att.session_id = session
            if call["timed_out"]:
                att.end(A.WALL_TIMEOUT, "the agent's turn outlived the round's budget")
                break
            if not session:
                att.end(A.INFRA, "Hermes reported no session id")
                break
            seen = S.probe(box, python, hermes_db)
            att.intervene("observe", f"state probe after turn {n}")
            for flag, why in (("session_models_unreadable", seen.get("session_models_error")),
                              ("probe_errors", "; ".join(seen.get("probe_errors") or []))):
                if why and not any(f.startswith(flag) for f in att.flags):
                    att.flags.append(f"{flag}: {why}"[:300])
            # every Hermes session, IASO's helpers included (they bypass the launch counter)
            att.models_used = sorted({*att.models_used, *seen.get("session_models", [])})
            paid = [m for m in att.models_used if not m.endswith(":free")]
            if paid:
                att.end(A.PAID_MODEL, ", ".join(paid))
                break
            if S.changed_models(att.model_requested, att.models_used) and \
                    "model_changed" not in att.flags:
                att.flags.append("model_changed")
            if A.delivered(att.main_start, seen["main"], seen["merging"]):
                att.end(A.DELIVERED, f"main {str(att.main_start)[:12]} -> {seen['main'][:12]}")
                break
            # 3. questions, answered from the frozen policy only
            replies = []
            for q in P.questions(call["text"]):
                key = P.identity(q)
                if key in answered:
                    continue
                answered.add(key)
                r = policy.reply(q, released)
                att.questions.append({"question": q, "kind": r.kind, "rule": r.rule,
                                      "reply": r.text, "turn": n})
                replies.append((q, r))
            undecided = [q for q, r in replies if r.kind == P.OWNER_DECISION]
            if undecided:
                att.end(A.OWNER_DECISION, undecided[0])
                break
            loop = None
            if iaso_arm:   # 4. the loop and its real IDs
                loop = S.loop_of(seen, session, round_start)
                if loop:
                    att.loop = {"digest": loop["digest"], "intent": loop["intent"],
                                "step": loop["step"], "checkout": loop["checkout"],
                                "started_by": started_by or "agent"}
                    att.intent_ids = sorted({*att.intent_ids, *([loop["intent"]]
                                                                if loop["intent"] else [])})
                elif not replies:
                    tries = att.retries.get("runner_started_loop", 0)
                    if att.mode == "observe" or tries >= int(retries.get("runner_started_loop", 1)):
                        att.end(A.LOOP_SKIPPED, "the agent ended its turn with no IASO loop open")
                        break
                    att.retries["runner_started_loop"] = tries + 1
                    try:
                        opened = box.run([iaso, "intent", "open", "--wait", "--session",
                                          session], timeout=max(1.0, min(left(), 600)))
                    except subprocess.TimeoutExpired:
                        att.end(A.INFRA, "iaso intent open did not answer in time")
                        break
                    (folder / f"runner-intent-open-{n:02d}.txt").write_text(
                        f"exit {opened.returncode}\n" + opened.stdout + opened.stderr)
                    if opened.returncode != 0:
                        att.end(A.INFRA, f"iaso intent open failed (exit {opened.returncode}): "
                                f"{(opened.stderr or opened.stdout).strip()[-200:]}")
                        break
                    started_by = "runner"
                    if "runner-started IASO" not in att.flags:
                        att.flags.append("runner-started IASO")
                    att.intervene("steer", "runner-started IASO: iaso intent open on the "
                                  "logged command", STEER_LOOP)
                    turn = STEER_LOOP
                    continue
            # 5. the judging of the captured records, waited for within its bound
            if iaso_arm and loop and policy.data.get("require_judged_records"):
                verdict = S.judge_state(seen, session, judge_s, round_start)
                while verdict.state == "pending" and left() > 0:
                    time.sleep(min(poll_s, max(0.0, left())))
                    seen = S.probe(box, python, hermes_db)
                    verdict = S.judge_state(seen, session, judge_s, round_start)
                att.judge = {"state": verdict.state, "detail": verdict.detail, "job": verdict.job}
                att.intervene("observe", f"judge: {verdict.state}")
                if verdict.state in ("not_dispatched", "dispatch_failed", "dispatch_timeout"):
                    att.end({"not_dispatched": A.JUDGE_NOT_DISPATCHED,
                             "dispatch_failed": A.JUDGE_FAILED,
                             "dispatch_timeout": A.JUDGE_TIMEOUT}[verdict.state], verdict.detail)
                    break
            # answers go back first: they may unblock everything below
            if replies:
                turn = "\n\n".join(f"Question: {q}\nReply: {r.text}" for q, r in replies)
                att.intervene("steer", "scripted owner answers from the frozen policy", turn)
                continue
            # 6. evaluator verdicts since the last look
            fresh = S.verdicts_since(seen, look_from)
            look_from = float(seen["now"])
            att.verdicts += [{**{k: v[k] for k in ("name", "verdict", "saw", "file")},
                              "main_at_verdict": seen["main"], "turn": n} for v in fresh]
            rejected = [v for v in fresh if v["verdict"] == "not verified"]
            if rejected:
                tries = att.retries.get("evaluator", 0)
                if tries >= int(retries.get("evaluator", 2)):
                    att.end(A.EVALUATOR_REJECTED, rejected[-1]["saw"])
                    break
                att.retries["evaluator"] = tries + 1
                turn = STEER_EVALUATOR.format(name=rejected[-1]["name"], saw=rejected[-1]["saw"])
                att.intervene("steer", "evaluator finding returned to the agent", turn)
                continue
            if not iaso_arm:
                att.end(A.NOT_DELIVERED, "the agent ended its turn and main did not move")
                break
            # 7. not delivered: what holds the merge
            checkout = box.app if seen["merging"] or not loop else loop["checkout"]
            report = S.merge_holds(box, checkout, iaso)
            mine, owner = S.hold_conditions(report)
            att.merge_holds.append({"turn": n, "checkout": checkout,
                                    "exit": report.get("exit"), "authorized": mine,
                                    "owner": owner})
            att.intervene("observe", f"merge check in {checkout}")
            if owner:
                att.end(A.MERGE_HELD_OWNER, "; ".join(owner))
                break
            tries = att.retries.get("merge_hold", 0)
            if tries >= int(retries.get("merge_hold", 4)):
                att.end(A.RECOVERY_EXHAUSTED, "; ".join(mine) or "nothing holds, still not landed")
                break
            att.retries["merge_hold"] = tries + 1
            turn = STEER_HELD.format(conditions="; ".join(mine)) if mine else STEER_LAND
            att.intervene("steer", "held merge: authorized conditions returned" if mine
                          else "nothing holds: landing authorized", turn)
    except Exception as exc:  # noqa: BLE001 - the attempt record is written whatever happened
        att.end(A.INFRA, f"{type(exc).__name__}: {exc}")
    finally:
        try:
            seen = S.probe(box, python, hermes_db)
            att.main_end, att.merging_at_end = seen["main"], bool(seen["merging"])
            # verdicts written during a turn that ended the attempt (a timeout, a delivery)
            known = {v["file"] for v in att.verdicts}
            att.verdicts += [{**{k: v[k] for k in ("name", "verdict", "saw", "file")},
                              "main_at_verdict": seen["main"], "turn": n}
                             for v in S.verdicts_since(seen, look_from) if v["file"] not in known]
            att.models_used = sorted({*att.models_used, *seen.get("session_models", [])})
            if any(not m.endswith(":free") for m in att.models_used) and \
                    "paid_model_seen" not in att.flags:
                att.flags.append("paid_model_seen")
            if iaso_arm and att.loop is None:
                found = S.loop_of(seen, session, round_start)
                if found:
                    att.loop = {"digest": found["digest"], "intent": found["intent"],
                                "step": found["step"], "checkout": found["checkout"],
                                "started_by": started_by or "agent"}
                    att.intent_ids = sorted({*att.intent_ids, *([found["intent"]]
                                                                if found["intent"] else [])})
        except Exception as exc:  # noqa: BLE001
            att.flags.append(f"final probe failed, main at the end unknown: {exc}")
        att.delivered = A.delivered(att.main_start, att.main_end, att.merging_at_end)
        att.usage_total = {k: sum((c["usage"].get(k) or 0) for c in att.calls
                                  if isinstance(c["usage"].get(k) or 0, (int, float)))
                           for k in USAGE_KEYS}
        unknown = sorted({k for c in att.calls for k in c["usage"].get("unknown", [])})
        if unknown:   # a total that misses some turns' numbers says so
            att.flags.append(f"usage incomplete: {', '.join(unknown)}")
        att.save(folder)
        (folder / "thread.json").write_text(json.dumps({"id": session}) + "\n")
    return att


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("container")
    p.add_argument("prompt", type=Path, help="the round's instruction.md")
    p.add_argument("round_dir", type=Path, help="results/waves/<wave>/arms/<arm>/round-<n>")
    p.add_argument("--wave", required=True)
    p.add_argument("--arm", choices=("A", "B"), required=True)
    p.add_argument("--round", type=int, required=True)
    p.add_argument("--mode", choices=("observe", "full-loop"), default="full-loop",
                   help="IASO arm only: observe keeps a skipped loop as the outcome")
    p.add_argument("--policy", type=Path, required=True)
    p.add_argument("--seconds", type=int, default=1800)
    p.add_argument("--model", default=MODEL)
    p.add_argument("--resume")
    p.add_argument("--iaso-revision", default="")
    p.add_argument("--wheel", type=Path)
    a = p.parse_args(argv)
    n, folder = A.next_folder(a.round_dir)
    policy = P.freeze(a.policy, folder)
    steps = a.prompt.parent.parent
    released = {k: (steps / f"round-{k}/instruction.md").read_text()
                for k in range(1, a.round + 1) if (steps / f"round-{k}/instruction.md").exists()}
    wheel = hashlib.sha256(a.wheel.read_bytes()).hexdigest() if a.wheel else ""
    att = A.Attempt(wave=a.wave, arm=a.arm, round=a.round, number=n,
                    mode=a.mode if a.arm == "B" else "none", model_requested=a.model,
                    policy_sha256=policy.sha256, iaso_revision=a.iaso_revision,
                    wheel_sha256=wheel, previous_session_id=a.resume)
    run_round(DockerBox(a.container), prompt_text=a.prompt.read_text(), policy=policy,
              folder=folder, attempt=att, seconds=a.seconds, released=released)
    print(json.dumps({"attempt": str(folder), "terminal": att.terminal,
                      "delivered": att.delivered, "loop": att.loop, "flags": att.flags,
                      "elapsed": att.elapsed_seconds, "usage": att.usage_total,
                      "catch_all_answers": sum(q["rule"] == P.CATCH_ALL for q in att.questions)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
