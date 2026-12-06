"""``iaso jev status``, ``iaso jev setup`` (sp2 7.3, SR-039) and ``iaso config``
(sp2 8.2, SR-041).

``jev setup`` records only the NAME of the environment variable that holds the credential;
iaso never reads, prints or stores the secret. ``config auto-approve on|off`` writes the
owner's ``config`` event through ``approvals.require_owner`` (refused under the session marker
and outside an interactive terminal, on every host) and the ``config.yaml`` mirror; ``on``
refuses, writing nothing, without JEV or its credential (DEC-143: no calibration is needed).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from iaso.capture.autoapprove import CALIBRATE_HINT

if TYPE_CHECKING:
    from iaso.api import Core

PROBE_TIMEOUT_S = 2.0
# jev status opens in plain words: what the judge is and whether it is on (report-d6c86341)
STATUS_WHAT = ("the judge (JEV): the outside model that reads what iaso writes down from your "
               "requests and confirms it or asks you")
STATUS_ON = "state: on"
STATUS_UNSET = "state: off, not set up; say \"set up the judge\" to turn it on"


class ConfigRefused(ValueError):
    """``config auto-approve on`` cannot be turned on (exit 1); nothing was written."""


def _probe(core: Core) -> tuple[bool, str | None, str]:
    """One cheap JEV call with a 2 s limit: ``(reachable, resolved version, note)``."""
    from iaso.judgment import JudgmentUnavailable, get_backend, judge_up

    try:
        backend = get_backend(core, hook=False)
    except JudgmentUnavailable as exc:
        return False, None, str(exc)
    if getattr(backend, "name", "") != "jev":
        return False, None, "; ".join(getattr(backend, "notices", ())) or "not configured"
    client = getattr(backend, "client", None)
    if client is not None:
        client.timeout_s = PROBE_TIMEOUT_S
    try:
        judgment = backend.entailment("ok", "ok", subject="probe", claim_kind="probe")
    except JudgmentUnavailable as exc:
        return False, None, str(exc)
    if judgment.backend.startswith("jev:"):
        judge_up(core.root, "JEV")  # SR-359 EX-3: the judge answered; its red line goes
        return True, judgment.backend.split(":", 1)[1], "ok"
    return False, None, getattr(client, "last_error", None) or "no answer"


def jev_status(core: Core, *, probe: bool = False) -> dict[str, Any]:
    from iaso.capture.autoapprove import auto_approve_state
    from iaso.capture.calibrate import latest_calibration
    from iaso.judgment.jev import SYSTEM_ONE_PATH, credential_env, endpoint_url, key_source
    from iaso.judgment.tiers import normalize_version, same_version

    judgment = core.config.judgment
    jev = dict(judgment.jev or {})
    name = credential_env(core.config)
    source = key_source(core.root, name=name)
    configured = str(judgment.backend).strip().lower() == "jev"
    out: dict[str, Any] = {
        "configured": configured, "backend": judgment.backend,
        "provider": jev.get("provider"),
        "endpoint": endpoint_url(str(jev.get("base_url") or ""),
                                 str(jev.get("path") or SYSTEM_ONE_PATH)),
        "credential_env": name, "credential": "present" if source else "absent",
        "model": jev.get("model"), "validated_against": jev.get("validated_against"),
    }
    from iaso.judgment.jev import output_form

    out["form"] = output_form(core.config)       # SR-183
    if source:
        out["credential_source"] = source  # a label (env, env-file, user-store), never a key
    if probe:
        reachable, version, note = _probe(core) if configured and source else \
            (False, None, "not configured" if not configured else "no credential")
        out.update({"reachable": reachable, "resolved_version": normalize_version(version),
                    "resolved_model": version, "probe": note})
        if version:
            validated = jev.get("validated_against")
            out["version_drift"] = bool(validated) and not same_version(version, validated)
    calibration = latest_calibration(core)
    if calibration is not None:
        per_kind = calibration.payload.get("per_kind") or {}
        out["calibrated_version"] = calibration.payload.get("model_version")
        from iaso.capture.calibrate import calibration_form, form_gap

        out["calibrated_form"] = calibration_form(calibration)
        out["form_needed"] = form_gap(core, calibration)
        out["calibration"] = {
            kind: {"passing": r.get("passing"), "threshold": r.get("threshold"),
                   "decisions": r.get("items"), "answers": r.get("answers") or 0,
                   "real_no": r.get("real_negatives"),
                   "generated_no": r.get("generated_negatives"),
                   "generated_counted": r.get("generated_counted"),
                   "quote_only": r.get("quote_only")}
            for kind, r in per_kind.items() if isinstance(r, Mapping)}
    else:
        out["calibration"] = f"none yet ({CALIBRATE_HINT})"
    state = auto_approve_state(core)
    out["auto_approve"] = state.reason if state.configured else "off"
    if state.mirror_mismatch:
        out["auto_approve_mirror"] = ("the settings file says automatic confirmation is on, "
                                      "but you never turned it on yourself, so it stays off "
                                      "(only you can turn it on)")
    return out


def status_lines(data: Mapping[str, Any]) -> list[str]:
    source = f", from {data['credential_source']}" if data.get("credential_source") else ""
    lines = [STATUS_WHAT,
             STATUS_ON if data["configured"]
             and data["credential"] == "present" else STATUS_UNSET,
             f"configured: {'yes' if data['configured'] else 'no'} (judgment.backend: "
             f"{data['backend']})",
             f"provider: {data.get('provider')}",
             f"endpoint: {data.get('endpoint')}",
             f"credential: {data['credential']} (variable {data['credential_env']}{source}; "
             "the value is never shown)"]
    if "reachable" in data:
        lines.append(f"reachable: {'yes' if data['reachable'] else 'no'} ({data['probe']})"
                     + (f", resolved version {data['resolved_version']} "
                        f"({data['resolved_model']})" if data.get("resolved_version") else ""))
        if data.get("version_drift"):
            lines.append(f"version drift: validated against {data.get('validated_against')}; "
                         "confident answers are escalated until it is revalidated")
    lines.append(f"question form: {data.get('form', 'yes_no')}")
    lines.append(f"model: {data.get('model')} (validated against "
                 f"{data.get('validated_against')})")
    calibration = data["calibration"]
    if isinstance(calibration, Mapping):
        lines.append(f"calibrated against: {data.get('calibrated_version')} "
                     f"(question form {data.get('calibrated_form')})")
        if data.get("form_needed"):
            lines.append(f"{data['form_needed']}; {CALIBRATE_HINT}")
        for kind, r in calibration.items():
            threshold = r.get("threshold")
            lines.append(f"  {kind}: {'passing' if r['passing'] else 'not passing'}; "
                         f"{r['decisions']} of your decisions ({r.get('answers') or 0} from "
                         f"your answers), 'no' examples "
                         f"{r['real_no']} real + {r['generated_counted']} generated counted "
                         f"(of {r['generated_no']}); threshold "
                         f"{'-' if threshold is None else f'{threshold:.3f}'}")
            if r.get("quote_only"):
                lines.append(f"    quote-only: {r['quote_only']} of {r['decisions']} judged on "
                             "the owner's quote alone, no whole message on file")
    else:
        lines.append(f"calibration: {calibration}")
    lines.append(f"auto-approve: {data['auto_approve']}")
    if data.get("auto_approve_mirror"):
        lines.append(f"warning: {data['auto_approve_mirror']}")
    return lines


def jev_setup(core: Core, *, env_var: str | None = None, base_url: str | None = None,
              provider: str | None = None, env_file: str | None = None) -> list[str]:
    """Record the provider, its model and the credential variable's NAME in the repository
    config; with ``env_file``, write the user-level ``jev.json`` that names the env file the
    key is read from in place. The key itself is never read into output, copied or logged."""
    import json
    from pathlib import Path

    from iaso.capture.configfile import update_section
    from iaso.capture.records import CaptureError
    from iaso.config import DEFAULT_JEV_PROVIDER, JEV_PROVIDERS, PROVIDER_KEYS
    from iaso.judgment.jev import parse_env_value, user_config_path

    chosen = (provider or "").strip().lower() or None
    if chosen is not None and chosen not in JEV_PROVIDERS:
        raise CaptureError(f"'{provider}' is not a JEV provider "
                           f"({', '.join(sorted(JEV_PROVIDERS))})")
    preset = JEV_PROVIDERS[chosen or DEFAULT_JEV_PROVIDER]
    name = (env_var or "").strip() or preset["credential_env"]
    if not name or not name.replace("_", "").isalnum() or name[0].isdigit():
        raise CaptureError(f"'{env_var}' is not an environment variable name")
    root = Path(core.root).resolve()
    env_path: Path | None = None
    if env_file:
        env_path = Path(env_file).expanduser().resolve()
        if env_path.is_relative_to(root):
            raise CaptureError(f"the env file {env_path} is inside the repository; keys are "
                               "never repository state: keep it outside")
        if user_config_path().resolve().is_relative_to(root):
            raise CaptureError("the user-level jev.json would be inside the repository")
    jev: dict[str, Any] = {"credential_env": name}
    if chosen is not None:
        jev = {"provider": chosen, "model": preset["model"], "credential_env": name}
    if base_url:
        jev["base_url"] = base_url
    # a provider choice replaces every provider-specific value an earlier setup left (its
    # endpoint, path, model and validated version), so a switch never keeps the old endpoint
    stale = PROVIDER_KEYS if chosen is not None else frozenset()
    update_section(core.root, "judgment", {"backend": "jev", "jev": jev},
                   drop={"jev": stale})
    lines = [f"iaso: judgment.backend jev, provider {chosen or DEFAULT_JEV_PROVIDER} "
             f"(model {jev.get('model') or preset['model']}); the credential is read from "
             f"{name}"]
    if env_path is not None:
        config = user_config_path()
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(json.dumps({"credential_env": name, "env_file": str(env_path)},
                                     indent=2) + "\n", encoding="utf-8")
        try:
            present = parse_env_value(env_path.read_text(encoding="utf-8-sig"), name)
        except (OSError, UnicodeDecodeError):
            present = None
        lines += [f"iaso: {name} is read in place from the env file {env_path} "
                  f"({'found' if present else 'not found'} there); the value is never copied",
                  f"iaso: wrote {config} (user-level, outside the repository)"]
    else:
        lines.append(f"iaso: set {name} in your own environment, never in the repository, or "
                     "name an env file outside it (\"/iaso jev setup "
                     f"{chosen or DEFAULT_JEV_PROVIDER} with the env file <path>\")")
    core.log_append("events", "jev-setup", {"credential_env": name, "base_url": base_url,
                                            "provider": chosen or DEFAULT_JEV_PROVIDER,
                                            "env_file": env_path is not None})
    lines.append("iaso: then check it with /iaso jev status")
    return lines


def judge_unset(core: Any) -> bool:
    """No judge was set up, or the chosen JEV has no key."""
    backend = str(core.config.judgment.backend or "").strip().lower()
    if backend in ("disabled", "fake"):
        return False
    if backend != "jev":
        return True
    from iaso.judgment.jev import credential_env, key_source

    return key_source(core.root, name=credential_env(core.config)) is None


def _mirror(core: Core, settings: Mapping[str, Any]) -> None:
    from iaso.capture.configfile import update_section

    update_section(core.root, "auto_approve", dict(settings))


def auto_approve(core: Core, on: bool, *, backend: str = "jev", min_probability: float = 0.9,
                 min_confidence: str = "high") -> Any:
    """The owner's switch. ``on`` checks JEV and its credential first (exit 1, nothing
    written; DEC-143: no calibration is needed), then asks y/N in the owner's terminal
    (``require_owner``)."""
    from iaso.approvals import refuse_under_marker, require_owner
    from iaso.capture.autoapprove import jev_ready

    command = f"config auto-approve {'on' if on else 'off'}"
    refuse_under_marker(command)
    settings = {"enabled": on, "backend": backend, "min_probability": float(min_probability),
                "min_confidence": min_confidence}
    if on:
        if backend != "jev":
            raise ConfigRefused("only the jev backend auto-approves")
        if min_confidence not in ("low", "medium", "high"):
            raise ConfigRefused("--min-confidence is low, medium or high")
        ready, why = jev_ready(core)
        if not ready:
            raise ConfigRefused(why)
        reachable, _, note = _probe(core)
        if not reachable:
            raise ConfigRefused(f"JEV did not answer ({note})")
    require_owner(command, f"turn auto-approval {'ON' if on else 'off'}"
                  + (f" (jev, min probability {min_probability}, min confidence "
                     f"{min_confidence}) for records restating your own words" if on else "")
                  + ", as yourself (by: owner)?")
    entry = core.log_append("events", "config", {"auto_approve": settings, "by": "owner"})
    _mirror(core, settings)
    return entry


def auto_approve_typed(core: Core, on: bool, *, prompt_digest: str, quote: str) -> Any:
    """The owner's typed ``/iaso auto-approve on|off`` (SR-115, DEC-016): the same owner
    ``config`` event the terminal writes, ``via: typed`` with the command as its proof (the
    prompt hook runs under the session marker). The caller (``typed.switch_now``) checked
    that the hook logged exactly that command. Thresholds the owner set in their terminal
    are kept; whether it takes effect (JEV and its credential) is ``auto_approve_state``'s,
    as for the terminal's switch."""
    from iaso.capture.autoapprove import owner_config
    from iaso.capture.ownerconfig import TYPED_VIA

    previous = owner_config(core.events()) or {}
    settings = {"enabled": on, "backend": "jev",
                "min_probability": float(previous.get("min_probability", 0.9)),
                "min_confidence": str(previous.get("min_confidence", "high"))}
    entry = core.log_append("events", "config", {
        "auto_approve": settings, "by": "owner", "via": TYPED_VIA,
        "prompt_digest": prompt_digest, "quote": quote})
    _mirror(core, settings)
    return entry


def config_show(core: Core) -> list[str]:
    from iaso.approvals import refuse_under_marker
    from iaso.capture.autoapprove import auto_approve_state

    refuse_under_marker("config show")
    state = auto_approve_state(core, with_model=True)
    mirror = core.config.auto_approve
    lines = [f"auto-approve: {'effective' if state.effective else state.reason}",
             f"  your last switch: {'on' if state.configured else 'off'}"
             + (f" (min probability {state.min_probability}, min confidence "
                f"{state.min_confidence})" if state.configured else ""),
             f"  config.yaml mirror: {'on' if mirror.enabled else 'off'}"
             + (" (no owner event: off)" if state.mirror_mismatch else ""),
             f"  calibrated against: {state.calibrated_version or 'none'}; last model seen: "
             f"{state.model_version or 'none'}"]
    lines.append(f"judgment backend: {core.config.judgment.backend}")
    return lines
