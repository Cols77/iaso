"""A scripted stand-in for OpenRouter's decisions address (/api/alpha/decisions): no network.
``script(model) -> "ok" | "credits" | "down" | "limited" | "limited:<Header>=<value>"`` says how
each request for ``model`` is answered: a verdict, HTTP 402 (credits out), a dropped answer
(HTTP 503) or a rate limit (HTTP 429)."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HEYGEN = "heygen/heygen-decision-1-turbo"
PERPLEXITY = "perplexity/pplx-decider-v1.3:free"
KEY = "or-test-key-abcdefghij"
BODY = "vendor-body-text"      # an error's body: it never reaches a log or a message


class DecisionsStub:
    def __init__(self, script=lambda model: "ok") -> None:
        self.script = script
        self.labels: dict[str, str] = {}     # model -> the choice it gives
        self.requests: list[dict] = []
        self.paths: list[str] = []
        self.auth: list[str] = []
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def do_POST(self) -> None:  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                stub.requests.append(body)
                stub.paths.append(self.path)
                stub.auth.append(self.headers.get("Authorization", ""))
                mode = stub.script(body["model"])
                if mode != "ok":
                    kind, _, header = mode.partition(":")
                    code = {"credits": 402, "limited": 429}.get(kind, 503)
                    data = json.dumps({"error": {"code": code, "message": BODY}}).encode()
                    self.send_response(code)
                    if header:
                        self.send_header(*header.split("=", 1))
                else:
                    answers = {}
                    for name, q in body["questions"].items():
                        if q["type"] == "noul":
                            answers[name] = {"type": "noul", "noul": 0.95}
                        else:
                            label = stub.labels.get(body["model"])
                            if label not in q["criteria"]:      # the two-rule question's own
                                label = ("benign" if "benign" in q["criteria"]
                                         else next(iter(q["criteria"])))
                            answers[name] = {"type": "choice", "choice": label,
                                             "probabilities": {label: 0.95}, "confidence": 0.95}
                    data = json.dumps({"model": body["model"], "answers": answers}).encode()
                    self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    @property
    def models(self) -> list[str]:
        return [r["model"] for r in self.requests]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def use_judge(repo: Path, stub: DecisionsStub, monkeypatch) -> None:
    """The judge configured against ``stub`` with the owner's one OpenRouter key."""

    (repo / ".iaso" / "config.yaml").write_text(
        "judgment:\n  backend: judge\n  hook_timeout_ms: 2000\n"
        f"  judge: {{base_url: '{stub.url}'}}\n", encoding="utf-8")
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    monkeypatch.setenv("HOME", str(repo.parent / "home"))


def judge_once(repo: Path):
    """One entailment judgment through the configured backend (CLI timeout, not a hook)."""
    from iaso.api import open_core
    from iaso.judgment import get_backend

    return get_backend(open_core(repo), hook=False).entailment(
        "build feature alpha", "build feature alpha", subject="INT-100",
        claim_kind="intent-readback")
