"""The judge adapter (spec 8.2): HeyGen Decision Turbo, then Perplexity Decider V1.3,
typed judgments.

Active only when a key resolves for the variable ``judgment.judge.credential_env`` names
(``OPENROUTER_API_KEY``): from the
process environment, then from the env file the user-level ``~/.config/iaso/judge.json``
names (read in place, never copied), then from the legacy raw-key store
``~/.config/iaso/judge``. A key is never read from inside the repository, and never written to
a log, record, notice or output. The client speaks the Decisions wire shapes pinned by
pi-agent-factory's vendor verification record (``POST {base_url}{path}`` with
``{state, model, questions}``; ``/api/alpha/decisions`` at OpenRouter) through
``urllib.request``: hard timeout ``judgment.hook_timeout_ms`` in hooks, 10 s on the command
line, no retries. A missing key, a timeout or any error raises ``JudgmentUnavailable`` naming
judge and the cause; nothing answers in its place (INT-029). Every judge judgment is logged as a
``judgment`` event carrying its request fingerprint. Judgments stay advisory: they never
confirm or freshen anything.
"""

from __future__ import annotations

import dataclasses
import json
import os
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from iaso import __version__, usage
from iaso.contracts import FidelityPacket, Judgment, LinkState, Record
from iaso.judgment.model import (
    DEFAULT_MODEL_ALIAS,
    JudgmentAnswer,
    JudgmentQuestion,
    JudgmentRecord,
    JudgmentRequest,
    make_record,
    question_set_hash,
    request_fingerprint,
    state_hash,
)
from iaso.judgment.tiers import Thresholds, route, same_version

API_KEY_ENV = "OPENROUTER_API_KEY"
DECISIONS_PATH = "/api/alpha/decisions"
CLI_TIMEOUT_S = 10.0
# a request flags a confirmed record only when the judge is sure it asks for different behaviour;
# 0.5 flagged messages that only named a topic (report-4075e815)
INTENT_CHANGE_BAR = 0.8
FIDELITY_LEVELS = ("drifts", "unsure", "fits")

# SR-183: the entailment question in its two forms (``judgment.judge.output``): one yes/no, or one
# choice over the three verdicts of the judge job, whose probability of ``supported`` is read.
YES_NO, CHOICE = "yes_no", "choice"
DECIDER_CHOICE_QUESTION = ("Compare the record with the owner's words and the confirmed records. "
                       "Which describes the record?")
DECIDER_CHOICES = {
    "supported": "it says what the owner said; rewording, concrete examples and labelled "
                 "assumptions are fine; nothing is added, dropped or changed",
    "beyond": "it adds a commitment (behaviour, scope or constraint) the owner did not ask "
              "for and that is not a labelled assumption",
    "contradicts": "it conflicts with the owner's words or with a confirmed record",
}


# SR-372: the record-approval question. Not "do the owner's words entail the record" (a formal
# record always says more than approximate words) but "does it contradict them or add intent
# they did not give"; ``benign`` (a restatement or a benign extension) is approved.
APPROVAL_FORM = "contradiction"
APPROVAL_QUESTION = ("Compare the record with the owner's words and answers. Does it "
                     "contradict them, add intent they did not give, or neither?")
APPROVAL_CHOICES = {
    "benign": "it restates the owner's words, or extends them with wording, detail, examples "
              "or edge cases the owner would not object to",
    "extends": "it adds intent the owner did not give: a behaviour, scope or feature they "
               "never asked for",
    "contradicts": "it reverses, negates or conflicts with the owner's words or answers",
}


def output_form(config: Any) -> str:
    """``yes_no`` (the default) or ``choice``: the form the judge's entailment question takes."""
    decider = getattr(getattr(config, "judgment", None), "judge", None) or {}
    return CHOICE if str(decider.get("output") or "").strip().lower() == CHOICE else YES_NO


# --------------------------------------------------------------------------- key


def user_store_path() -> Path:
    return Path.home() / ".config" / "iaso" / "judge"


def _valid_key(value: str) -> bool:
    return bool(value) and value.isascii() and value.isprintable() and not any(
        c.isspace() for c in value)


def _store_key(root: Path | None, name: str) -> str | None:
    from iaso.legacy_settings import old_user_store_path

    store = user_store_path()
    try:
        if _inside(store, root):
            return None  # keys are never repository state
        try:
            value = store.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            store = old_user_store_path(store)
            if name != API_KEY_ENV or _inside(store, root):
                return None
            value = store.read_text(encoding="utf-8").strip()
            # The retired store can also contain credentials for a different service.
            if not value.startswith("sk-or-v1-"):
                return None
    except (OSError, UnicodeError):
        return None
    return value if _valid_key(value) else None


def credential_env(config: Any) -> str:
    """The NAME of the environment variable holding the judge credential (sp2 C7)."""
    decider = getattr(getattr(config, "judgment", None), "judge", None) or {}
    name = str(decider.get("credential_env") or API_KEY_ENV).strip()
    return name if name and name.replace("_", "").isalnum() else API_KEY_ENV


def user_config_path() -> Path:
    """The user-level ``judge.json``: ``{"credential_env": NAME, "env_file": PATH}``. It names
    where the credential lives; it never holds the credential."""
    return Path.home() / ".config" / "iaso" / "judge.json"


def _inside(path: Path, root: Path | None) -> bool:
    return root is not None and path.resolve().is_relative_to(Path(root).resolve())


def user_env_file(root: Path | None = None) -> Path | None:
    """The env file ``judge.json`` names: absolute, outside the repository, else None."""
    from iaso.legacy_settings import old_user_config_path

    config = user_config_path()
    try:
        if _inside(config, root):
            return None
        try:
            text = config.read_text(encoding="utf-8")
        except FileNotFoundError:
            config = old_user_config_path(config)
            if _inside(config, root):
                return None
            text = config.read_text(encoding="utf-8")
        data = json.loads(text)
        raw = data.get("env_file") if isinstance(data, dict) else None
        if not isinstance(raw, str) or not raw.strip():
            return None
        path = Path(raw.strip()).expanduser()
        if not path.is_absolute() or _inside(path, root):
            return None  # keys are never repository state
        return path.resolve()
    except (OSError, ValueError):
        return None


def parse_env_value(text: str, name: str) -> str | None:
    """The value of ``name`` in env-file text (``KEY=VALUE`` lines, an optional ``export``,
    optional quotes; comments and blank lines ignored). The last assignment wins."""
    found: str | None = None
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, sep, value = line.partition("=")
        if not sep or key.strip() != name:
            continue
        value = value.strip()
        if value[:1] in ("'", '"'):
            end = value.find(value[0], 1)
            value = value[1:end] if end > 0 else value[1:]
        else:
            value = value.split(" #", 1)[0].split("\t#", 1)[0].strip()
        found = value
    return found


def _env_file_key(root: Path | None, name: str) -> str | None:
    path = user_env_file(root)
    if path is None:
        return None
    try:
        value = parse_env_value(path.read_text(encoding="utf-8-sig"), name)
    except (OSError, UnicodeDecodeError):
        return None
    return value if value is not None and _valid_key(value) else None


def _lookup(root: Path | None, env: Mapping[str, str] | None,
            name: str) -> tuple[str, str] | None:
    """``(source label, key)``: the process environment, then the user env file, then the
    legacy raw-key store."""
    value = (os.environ if env is None else env).get(name, "").strip()
    if _valid_key(value):
        return "env", value
    value = _env_file_key(root, name) or ""
    if value:
        return "env-file", value
    value = _store_key(root, name) or ""
    return ("user-store", value) if value else None


def key_source(root: Path | None = None, env: Mapping[str, str] | None = None,
               name: str = API_KEY_ENV) -> str | None:
    """``env``, ``env-file``, ``user-store`` or None. Never returns the key itself."""
    found = _lookup(root, env, name)
    return found[0] if found else None


def resolve_key(root: Path | None = None, env: Mapping[str, str] | None = None,
                name: str = API_KEY_ENV) -> str | None:
    found = _lookup(root, env, name)
    return found[1] if found else None


# --------------------------------------------------------------------------- client


def _usage(raw: Mapping[str, Any]) -> dict[str, int | float]:
    """The numeric usage fields as sent: token counts stay integers, a gateway's ``cost``
    stays a float."""
    return {str(k): v for k, v in raw.items()
            if isinstance(v, (int, float)) and not isinstance(v, bool)}


def _answer(kind: str, raw: Mapping[str, Any]) -> JudgmentAnswer:
    if raw.get("type") != kind:
        raise ValueError(f"answer type {raw.get('type')!r} does not match {kind!r}")
    if kind == "noul":
        return JudgmentAnswer.from_noul(float(raw["noul"]))
    if kind == "choice":
        return JudgmentAnswer.from_vendor("choice", str(raw["choice"]),
                                          dict(raw.get("probabilities") or {}),
                                          float(raw["confidence"]))
    return JudgmentAnswer.from_vendor("score", float(raw["score"]),
                                      dict(raw.get("probabilities") or {}),
                                      float(raw["confidence"]))


def endpoint_url(base_url: str, path: str | None = None) -> str:
    """``base_url`` joined with the Decisions ``path`` (one slash between them)."""
    return base_url.rstrip("/") + "/" + (path or DECISIONS_PATH).lstrip("/")


LOGGED_CHOICES = 6     # a question over 254 files does not log 254 probabilities
DAY_S = 86_400
RETRY_S = 15           # when the service does not say how long to wait
MINUTE_WAIT_S = 120      # a reset later than this is a daily limit, not the per-minute one


def _wait_s(headers: Mapping[str, str]) -> int | None:
    """How long a rate limit asks to wait: ``Retry-After`` (seconds), else
    ``X-RateLimit-Reset`` (milliseconds since the epoch, all OpenRouter sends for its free
    models). None when neither is usable."""
    def number(name: str) -> int | None:
        text = str(headers.get(name) or "").strip()
        return int(text) if text.isascii() and text.isdigit() and len(text) < 16 else None

    wait, reset = number("Retry-After"), number("X-RateLimit-Reset")
    if wait is None and reset is not None:
        wait = round(reset / 1000 - time.time())
    return wait if wait is not None and 0 < wait <= 31 * DAY_S else None


def _why_down(error: str, wait_s: int | None, credits_out: bool) -> str:
    """The cause the owner or the agent can act on: when to try again, or that credits are out."""
    if error == "HTTP 429":
        if wait_s is None:
            when = "in a minute; if it repeats, a daily limit may be used up"
        elif wait_s <= MINUTE_WAIT_S:
            when = f"in {wait_s} s"
        else:
            at = time.strftime("%Y-%m-%d %H:%M", time.gmtime(time.time() + wait_s))
            when = f"after {at} UTC"
        error = f"HTTP 429, a rate limit: try again {when}"
    return f"{error}; the OpenRouter credits are used up (HTTP 402), adding some ends this" \
        if credits_out else error


class DeciderClient:
    """Minimal ``urllib`` client of the Decisions endpoint (``/api/alpha/decisions`` at
    OpenRouter). Never raises: it fails safe."""

    def __init__(self, *, base_url: str, key: str, timeout_s: float,
                 path: str = DECISIONS_PATH) -> None:
        self.url = endpoint_url(base_url, path)
        self.key = key
        self.timeout_s = timeout_s
        self.last_error: str | None = None
        self.wait_s: int | None = None      # what the last failure asked to wait

    def judge(self, request: JudgmentRequest) -> JudgmentRecord:
        import urllib.error  # imported here: the hooks only look for the credential, and
        import urllib.request  # the network modules cost import time

        from iaso import timebox
        from iaso.normalize import utc_now

        body = json.dumps({"state": request.state, "model": request.model,
                           "questions": {name: q.to_wire() for name, q in request.questions}},
                          ensure_ascii=False).encode("utf-8")
        http = urllib.request.Request(self.url, data=body, method="POST", headers={
            "Authorization": f"Bearer {self.key}", "Content-Type": "application/json",
            "Accept": "application/json", "User-Agent": f"iaso/{__version__}"})
        self.last_error = None
        try:
            with urllib.request.urlopen(http, timeout=timebox.cap(self.timeout_s)) as response:  # noqa: S310
                raw = response.read()
        except urllib.error.HTTPError as exc:
            self.last_error = f"HTTP {exc.code}"
            self.wait_s = _wait_s(exc.headers)
            return make_record(request, outcome="unavailable", timestamp=utc_now())
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            self.last_error = "timeout" if "timed out" in str(exc) else type(exc).__name__
            return make_record(request, outcome="unavailable", timestamp=utc_now())
        try:
            data = json.loads(raw.decode("utf-8"))
            model = data["model"]
            if not isinstance(model, str) or not model:
                raise ValueError("no resolved model")
            answers_raw = data["answers"]
            answers = {name: _answer(q.kind, answers_raw[name]) for name, q in request.questions}
            usage = data.get("usage")
            usage = _usage(usage) if isinstance(usage, Mapping) else None
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            self.last_error = f"malformed response ({type(exc).__name__})"
            return make_record(request, outcome="invalid", timestamp=utc_now())
        return make_record(request, outcome="ok", timestamp=utc_now(), resolved_version=model,
                           answers=answers, usage=usage)


# --------------------------------------------------------------------------- backend


class DeciderBackend:
    """``JudgmentBackend`` over judge. A call judge cannot answer raises ``JudgmentUnavailable``."""

    name = "judge"

    def __init__(self, core: Any, client: DeciderClient, *, model: str,
                 validated_against: str | None, thresholds: Thresholds,
                 fallback_model: str | None = None) -> None:
        self.fallback_model = fallback_model
        self.core = core
        self.root = Path(core.root)
        self.client = client
        self.model = model
        self.validated_against = validated_against
        self.thresholds = thresholds
        self.notices: tuple[str, ...] = ()
        self._down: str | None = None
        self.retry_s: float | None = None    # after a failure: when to ask again; None: no use
        self.resolved_version: str | None = None
        self._kept: list[Mapping[str, Any]] | None = None    # ``keep_contradictions``
        self.reuse = True       # a hint asked word for word this week is answered without a call

    @property
    def version(self) -> str:
        """The resolved model version of the last answer, else the configured alias."""
        return self.resolved_version or self.model

    @property
    def available(self) -> bool:
        """False once a call failed: the rest of this process raises the same error."""
        return self._down is None

    # -- wiring
    def _logged(self, request: Any, record: Any) -> None:
        """SR-467: the decision model's call is a model run of the log, as any job's."""
        from iaso import modelruns

        modelruns.record(self.root, f"judge-{time.strftime('%H%M%S')}", "judge",
                         "decision-model", request.model,
                         "ran" if record.outcome == "ok" else "failed",
                         "" if record.outcome == "ok" else str(self.client.last_error or ""))

    def _request(self, questions: Sequence[tuple[str, JudgmentQuestion]], prefix: str,
                 paths: Sequence[str] = ()) -> JudgmentRequest:
        from iaso.judgment.state import assemble_state, context_limits

        state = assemble_state(self.root, paths, questions, prefix=prefix,
                               tracked=None if paths else (),
                               limits=context_limits(self.validated_against))
        return JudgmentRequest(state=state.text, questions=tuple(questions),
                               model=self.model, truncation=state.truncation)

    def _ask(self, questions: Sequence[tuple[str, JudgmentQuestion]], prefix: str,
             paths: Sequence[str] = (), *, hint: bool = False) -> JudgmentRecord:
        """``hint``: the answer only hints, so one of this week may do. Any program here can write
        the file that keeps them, so an answer that decides something alone (an approval, a link
        renewal, a hold) is always asked."""
        from iaso.judgment import JudgmentUnavailable, reuse

        request = self._request(questions, prefix, paths)
        hint = hint and self.reuse
        if hint and (known := reuse.get(self.root, request)) is not None:
            self.resolved_version = known.resolved_version
            return known
        if self._down is not None:
            raise JudgmentUnavailable("decision", self._down)
        started = time.monotonic()
        record = self.client.judge(request)
        usage.record(self.root, host="judge", kind="judge", model=request.model,
                     seconds=time.monotonic() - started, raw={"usage": record.usage},
                     result=record.outcome)
        self._logged(request, record)
        if hint and record.outcome == "ok":
            reuse.put(self.root, request, record)
        heygen_out_of_credits = False
        credits_out = self.client.last_error == "HTTP 402"
        if record.outcome != "ok" and self.fallback_model:
            # HeyGen out of credits (402) or unreachable: the same question to the fallback;
            # the next call asks the first model again
            heygen_out_of_credits = (self.model == DEFAULT_MODEL_ALIAS
                                     and self.client.last_error == "HTTP 402")
            request = dataclasses.replace(request, model=self.fallback_model)
            started = time.monotonic()
            record = self.client.judge(request)
            usage.record(self.root, host="judge", kind="judge", model=request.model,
                         seconds=time.monotonic() - started, raw={"usage": record.usage},
                         result=record.outcome)
            self._logged(request, record)
        if record.outcome != "ok":
            # no retries: the rest of this process raises the same error
            error = str(self.client.last_error or record.outcome)
            if error not in ("HTTP 401", "HTTP 402", "HTTP 403"):   # the key, or the credits
                self.retry_s = self.client.wait_s or RETRY_S
            self._down = _why_down(error, self.client.wait_s, credits_out or error == "HTTP 402")
            raise JudgmentUnavailable("decision", self._down)
        self.resolved_version = record.resolved_version
        if record.resolved_version:
            from iaso.judgment.lastmodel import record as remember

            remember(self.root, record.resolved_version,
                     heygen_out_of_credits=heygen_out_of_credits)
        return record

    def _judgment(self, record: JudgmentRecord, name: str, action: str, subject: str,
                  verdict: str, probability: float | None = None,
                  confidence: float | None = None, **extra: Any) -> Judgment:
        from iaso.judgment.common import confidence_label

        answer = record.answers[name]
        if confidence is not None:
            answer = dataclasses.replace(answer, confidence=confidence)
        tier = route(answer.confidence, self.thresholds,
                     resolved_version=record.resolved_version,
                     validated_against=self.validated_against)
        judgment = Judgment(action=action, subject=subject, verdict=verdict,  # type: ignore[arg-type]
                            confidence=round(answer.confidence, 6), tier=tier,
                            backend=f"judge:{record.resolved_version}",
                            fingerprint=record.request_fingerprint,
                            reasons=(f"{answer.kind} answer {answer.value}",),
                            probability=(_probability(answer, verdict) if probability is None
                                         else round(probability, 6)),
                            confidence_label=confidence_label(  # type: ignore[arg-type]
                                answer.confidence))
        payload = {"subject": subject, "action": action, "verdict": verdict,
                   "confidence": judgment.confidence, "tier": tier,
                   "backend": judgment.backend, "fingerprint": judgment.fingerprint,
                   "version_drift": (self.validated_against is not None and not same_version(
                       record.resolved_version, self.validated_against)),
                   "model_version": record.resolved_version,
                   "probability": judgment.probability,
                   "confidence_label": judgment.confidence_label}
        if answer.kind != "noul":       # the other choices' too, the likeliest few
            payload["probabilities"] = {k: round(p, 4) for k, p in sorted(
                answer.probabilities.items(), key=lambda kv: -kv[1])[:LOGGED_CHOICES]}
        payload.update(extra)
        try:
            self.core.log_append("events", "judgment", payload)
        except OSError:
            pass
        return judgment

    # -- JudgmentBackend
    def intent_change(self, prompt: str, records: Sequence[Record]) -> Sequence[Judgment]:
        from iaso.judgment.common import record_text

        if not records:
            return []
        questions = [(r.id, JudgmentQuestion.noul(
            f"Does the user's request ask for new or different behaviour than the confirmed "
            f"requirement {r.id} states (a change, contradiction or extension)? Merely naming "
            "its topic, asking for status, or asking to run, push, relay or report does not.",
            "the request asks for different behaviour", "the request leaves it as it is"))
            for r in records]
        prefix = "Request:\n" + prompt + "\n\n" + "\n".join(
            f"{r.id}: {record_text(r)}" for r in records) + "\n"
        record = self._ask(questions, prefix, hint=True)
        return [self._judgment(record, r.id, "intent-change", r.id,
                               "change" if float(record.answers[r.id].value) >= INTENT_CHANGE_BAR
                               else "no-change") for r in records]

    def drift_triage(self, states: Sequence[LinkState],
                     texts: Mapping[str, tuple[str, str]]) -> Sequence[Judgment]:
        from iaso.hashing import target_path
        from iaso.judgment.state import is_secret_path

        chosen = [s for s in states if s.link.id in texts
                  and not is_secret_path(target_path(s.link.target) or "")]
        if not chosen:
            return []
        questions = [(s.link.id, JudgmentQuestion.noul(
            f"Is the change of link end {s.link.id} material (behaviour or meaning), rather "
            "than cosmetic (comments, docstrings, formatting)?", "material", "cosmetic"))
            for s in chosen]
        prefix = "".join(f"--- {s.link.id} before ---\n{texts[s.link.id][0]}\n"
                         f"--- {s.link.id} after ---\n{texts[s.link.id][1]}\n" for s in chosen)
        record = self._ask(questions, prefix)
        return [self._judgment(record, s.link.id, "drift-triage", s.link.id,
                               "material" if float(record.answers[s.link.id].value) >= 0.5
                               else "cosmetic") for s in chosen]

    def fidelity(self, packet: FidelityPacket) -> Judgment:
        examples = "\n".join(
            f"{e.id}: {e.criterion}" if e.criterion
            else f"{e.id}: given {e.given}; when {e.when}; then {e.then}"
            for e in packet.examples)
        prefix = (f"Requirement {packet.requirement}: {packet.statement}\n{examples}\n"
                  "Evidence: " + ", ".join(f"{e.get('node_id')} {e.get('state')}"
                                           for e in packet.evidence) + "\n")
        paths = [str(e["path"]) for e in packet.ends if e.get("path") and not e.get("missing")]
        question = JudgmentQuestion.score(
            f"How well do the linked code and tests fit requirement {packet.requirement} and "
            "its examples?", list(FIDELITY_LEVELS))
        record = self._ask([("fidelity", question)], prefix, paths)
        level = max(0, min(len(FIDELITY_LEVELS) - 1,
                           round(float(record.answers["fidelity"].value))))
        hashes = {str(e["link"]): e.get("hash") for e in packet.ends}
        return self._judgment(record, "fidelity", "fidelity", packet.requirement,
                              FIDELITY_LEVELS[level], requirement_hash=packet.requirement_hash,
                              end_hashes=hashes, note="decision judge score (advisory)")

    # -- sp2 11.2
    def entailment(self, premise: str, hypothesis: str, *, subject: str, claim_kind: str,
                   quote_only: str | None = None) -> Judgment:
        """Do the owner's words (the premise) support every part of the claim? A Noul; the
        judgment's probability is the vendor's probability of its verdict (sp2 8.2).
        ``quote_only`` (SR-190) is why the premise is the quote alone; the entry says so."""
        mark = {"premise": "quote-only", "premise_reason": quote_only} if quote_only else {}
        prefix = (f"Owner's words:\n{premise}\n\nClaim ({claim_kind}, {subject}):\n"
                  f"{hypothesis}\n")
        if output_form(self.core.config) == CHOICE:
            # SR-183: one choice over supported, beyond and contradicts; the probability read
            # is that of supported (the vendor's p of the verdict, as for a Noul: 1 - p when
            # the choice is not supported, so calibration reads p of supported either way)
            record = self._ask([("entailment", JudgmentQuestion.choice(
                DECIDER_CHOICE_QUESTION, DECIDER_CHOICES))], prefix)
            answer = record.answers["entailment"]
            label = str(answer.value)
            p = float(answer.probabilities.get("supported", 1.0 if label == "supported"
                                               else 0.0))
            verdict = "entailed" if label == "supported" else "not-entailed"
            return self._judgment(record, "entailment", "faithfulness", subject, verdict,
                                  probability=p if verdict == "entailed" else 1.0 - p,
                                  claim_kind=claim_kind, form=CHOICE, choice=label, **mark)
        question = JudgmentQuestion.noul(
            "Do the owner's words support every part of the claim, with nothing added, "
            "dropped or changed?", "the owner's words support the whole claim",
            "the claim adds, drops or changes something the owner did not say")
        record = self._ask([("entailment", question)], prefix)
        p = float(record.answers["entailment"].value)
        verdict = "entailed" if p >= 0.5 else "not-entailed"
        return self._judgment(record, "entailment", "faithfulness", subject, verdict,
                              claim_kind=claim_kind, form=YES_NO, **mark)

    def approval(self, premise: str, hypothesis: str, *, subject: str,
                 claim_kind: str) -> Judgment:
        """SR-372: does the claim contradict the owner's words, add intent they did not give,
        or neither? The verdict is the label (``benign``, ``extends``, ``contradicts``); the
        probability is that of ``benign`` whatever the label, so a floor reads it directly."""
        prefix = (f"Owner's words:\n{premise}\n\nClaim ({claim_kind}, {subject}):\n"
                  f"{hypothesis}\n")
        record = self._ask([("approval", JudgmentQuestion.choice(
            APPROVAL_QUESTION, APPROVAL_CHOICES))], prefix)
        answer = record.answers["approval"]
        label = str(answer.value)
        benign = float(answer.probabilities.get("benign", 1.0 if label == "benign" else 0.0))
        return self._judgment(record, "approval", "faithfulness", subject, label,
                              probability=benign, claim_kind=claim_kind, form=APPROVAL_FORM)

    def yes_probability(self, instructions: str, context: str, *, true: str = "yes",
                        false: str = "no") -> float | None:
        """The probability of ``yes`` for one typed yes/no question over ``context``, or None
        when judge could not answer (the side-by-side evaluation counts that as no answer)."""
        from iaso.judgment import JudgmentUnavailable

        try:
            record = self._ask([("yes_no", JudgmentQuestion.noul(instructions, true, false))],
                               context)
        except JudgmentUnavailable:
            return None
        return float(record.answers["yes_no"].value)

    def keep_contradictions(self) -> None:
        """From now on ``contradiction`` gives the logged verdict of a pair judged before: the
        same texts and question, by the model configured now or its fallback. For the clarify
        gate, whose rerun after a rate limit asks only the pairs not judged yet."""
        self._kept = [e.payload for e in self.core.log_read("events", ["judgment"],
                                                              having=['"contradiction"'])
                      if e.payload.get("action") == "contradiction"
                      and any(same_version(e.payload.get("model_version"), model)
                              for model in (self.model, self.fallback_model))]

    def _kept_judgment(self, request: JudgmentRequest, subject: str) -> Judgment | None:
        state, asked = state_hash(request.state), question_set_hash(request.questions)
        for p in reversed(self._kept or ()):        # the latest verdict on the pair
            version = str(p.get("model_version"))
            if p.get("subject") == subject and p.get("fingerprint") == request_fingerprint(
                    state, asked, version):
                self.resolved_version = version
                confidence = float(p["confidence"])
                return Judgment(
                    action="contradiction", subject=subject, verdict=str(p["verdict"]),
                    confidence=confidence, backend=str(p["backend"]),
                    tier=route(confidence, self.thresholds, resolved_version=version,
                               validated_against=self.validated_against),
                    fingerprint=str(p["fingerprint"]), probability=p.get("probability"),
                    confidence_label=p.get("confidence_label"))
        return None

    def contradiction(self, prompt: str, record: Record) -> Judgment:
        from iaso.judgment.common import record_text

        question = JudgmentQuestion.choice(
            f"Does the request contradict the confirmed requirement {record.id} (negate, "
            "replace or reverse a confirmed example or its statement), extend it (add "
            "behaviour beside it), overlap it (cover what it already covers), or leave it "
            "as it is?",
            {"contradicts": "it negates, replaces or reverses confirmed behaviour",
             "overlaps": "it restates or covers what the confirmed requirement already says",
             "extends": "it adds behaviour beside the confirmed behaviour",
             "benign": "a mention, a question or a tidy-up; the behaviour stays"})
        prefix = f"Request:\n{prompt}\n\n{record.id}: {record_text(record)}\n"
        questions = [("contradiction", question)]
        if self._kept and (kept := self._kept_judgment(self._request(questions, prefix),
                                                       record.id)):
            return kept
        answer = self._ask(questions, prefix, hint=True)
        return self._judgment(answer, "contradiction", "contradiction", record.id,
                              str(answer.answers["contradiction"].value),
                              pair=answer.state_hash)    # which other text it was asked against

    def rule_pair(self, earlier: Record, new: Record) -> Judgment:
        """What becomes of ``earlier`` once ``new`` is added: both stay (``benign``), they clash
        (``contradicts``) or one repeats the other (``overlaps``); ``unsure`` in between, which is
        for the agent alone. ``contradiction`` is written for a message of the owner's: between
        rules it put a question to the owner for 18 of 38 real new ones, this one for 3."""
        questions = [("contradiction", RULE_PAIR)]
        prefix = (f"EARLIER RULE, in force today:\n{_rule(earlier)}\n\n"
                  f"NEW RULE, about to be added:\n{_rule(new)}\n")
        if self._kept and (kept := self._kept_judgment(self._request(questions, prefix),
                                                       new.id)):
            return kept
        record = self._ask(questions, prefix, hint=True)
        p = record.answers["contradiction"].probabilities
        stay, clash = p.get("both stay", 0.0), p.get("clash", 0.0)
        verdict, sure = (("benign", stay) if stay >= BOTH_STAY else
                         ("unsure", stay) if stay >= MAYBE_STAY else
                         ("contradicts", clash) if clash >= p.get("duplicate", 0.0) else
                         ("overlaps", 1 - stay))
        return self._judgment(record, "contradiction", "contradiction", new.id, verdict,
                              probability=sure, confidence=sure, pair=record.state_hash)

    def clashes(self, new: str, rules: Mapping[str, str]) -> dict[str, float]:
        """How likely the requirement ``new`` cannot be followed together with each of ``rules``
        (id -> text). Only a hint: as sure as ``rule_pair`` it is not."""
        out: dict[str, float] = {}
        ids = list(rules)
        for at in range(0, len(ids), CLASHES_A_REQUEST):
            part = ids[at:at + CLASHES_A_REQUEST]
            record = self._ask([(i, JudgmentQuestion.noul(
                "Is there a situation in which this other rule of the same product and the new "
                f"rule cannot both be followed: \"{rules[i]}\"",
                "yes, following one means breaking the other",
                "no, they are about different things or both can be followed")) for i in part],
                f"NEW RULE, about to be added:\n{new}\n", hint=True)
            out |= {i: float(record.answers[i].value) for i in part}
        return out

    def choose(self, question: str, options: Sequence[str], *, subject: str,
               context: str = "") -> Judgment:
        choices: dict[str, str | None] = {str(o): None for o in list(options)[:254]}
        choices["none"] = "none of these"
        record = self._ask([("choose", JudgmentQuestion.choice(question, choices))],
                           f"Context:\n{context}\n")
        return self._judgment(record, "choose", "ownership", subject,
                              str(record.answers["choose"].value))

    def ask(self, question: str, context: str, *, subject: str, action: str) -> Judgment:
        record = self._ask([("ask", JudgmentQuestion.noul(question, "yes", "no"))],
                           f"Context:\n{context}\n", hint=action in ("alignment", "ownership"))
        p = float(record.answers["ask"].value)
        return self._judgment(record, "ask", action, subject, "yes" if p >= 0.5 else "no")


RULE_PAIR = JudgmentQuestion.choice(
    "Both rules are for the same product. Once the new rule is added, what should happen to the "
    "earlier rule?",
    {"both stay": "they are about different things or different situations, or the new one adds to "
                  "the earlier one; each still says something the other does not, and both can be "
                  "followed",
     "clash": "in some situation the two cannot both be followed: the new rule changes or "
              "reverses what the earlier rule says",
     "duplicate": "the new rule already says what the earlier rule says, so keeping the earlier "
                  "one is pointless"})
# Both from 108 labelled pairs. On 128 others: under the second, 31 of 58 real ones and 2 of 70
# false; under the first, 41 and 9.
BOTH_STAY, MAYBE_STAY = 0.92, 0.8
CLASHES_A_REQUEST = 24


def _rule(record: Record) -> str:
    return "\n".join([str(record.fields.get("statement") or record.title).strip(), *(
        f"- given {e.given}, when {e.when}, then {e.then}" for e in record.examples)])


def _probability(answer: JudgmentAnswer, verdict: str) -> float:
    """The probability of the verdict: a Noul's ``true`` probability for a positive verdict
    and its ``false`` probability otherwise; a choice's probability of its label."""
    if answer.kind == "noul":
        p = float(answer.value)
        positive = verdict in ("entailed", "yes", "change", "material")
        return round(p if positive else 1 - p, 6)
    try:
        return round(float(answer.probabilities.get(str(answer.value), answer.confidence)), 6)
    except (TypeError, ValueError):
        return round(float(answer.confidence), 6)


def model_in_use(root: Any, config: Any) -> str:
    """The decision model asked first: the owner's pick in the model menu (SR-481), else the
    project's, else the default."""
    from iaso.understand import modelmenu

    if (owned := modelmenu.pick("judge", root)) and owned[0] == "openrouter":
        return str(owned[1])
    return str(dict(config.judgment.judge or {}).get("model") or DEFAULT_MODEL_ALIAS)


def open_decider(core: Any, config: Any, *, hook: bool, thresholds: Thresholds) -> Any:
    """The judge backend when a key exists; else ``JudgmentUnavailable`` naming judge and the
    missing key (INT-029: no rule-based judge answers in its place)."""
    from iaso.judgment import JudgmentUnavailable

    root = Path(core.root)
    name = credential_env(config)
    key = resolve_key(root, name=name)
    if key is None:
        raise JudgmentUnavailable("decision", f"no judge key ({name} is not in the environment, "
                                  "nor in the env file ~/.config/iaso/judge.json names)",
                                  code="no-key", detail=f"{name} not found")
    decider = dict(config.judgment.judge or {})
    timeout = (max(0.05, float(config.judgment.hook_timeout_ms) / 1000.0) if hook
               else CLI_TIMEOUT_S)
    client = DeciderClient(base_url=str(decider.get("base_url") or "https://openrouter.ai"),
                           key=key, timeout_s=timeout,
                           path=str(decider.get("path") or DECISIONS_PATH))
    validated = decider.get("validated_against")
    return DeciderBackend(core, client, model=model_in_use(getattr(core, "root", None), config),
                      validated_against=str(validated) if validated else None,
                      thresholds=thresholds, fallback_model=decider.get("fallback_model"))
