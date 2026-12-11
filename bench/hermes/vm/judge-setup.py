"""IASO arm only: name the judge on the free OpenRouter decider, no paid model (owner 2026-12-07:
free models only). Runs with /opt/iaso/bin/python in /app. A wheel from main calls it the judge
(judgment.backend judge, judgment.judge, ~/.config/iaso/judge.json); an older one JEV
(judgment.backend jev, judgment.jev, jev.json). The key stays in Hermes's .env; the json file
names that file, never the key."""
import importlib.util
import json
import pathlib

import yaml

FREE_JUDGE = "perplexity/pplx-decider-v1.3:free"
new = importlib.util.find_spec("iaso.judgment.decider") is not None
name = "judge" if new else "jev"
settings = {"base_url": "https://openrouter.ai", "path": "/api/alpha/decisions",
            "model": FREE_JUDGE, "validated_against": FREE_JUDGE,
            "credential_env": "OPENROUTER_API_KEY"}
settings.update({"fallback_model": FREE_JUDGE} if new else {"provider": "openrouter"})
path = pathlib.Path("/app/.iaso/config.yaml")
cfg = yaml.safe_load(path.read_text()) or {}
judgment = cfg.setdefault("judgment", {})
judgment.update(backend=name)
judgment[name] = settings
judgment.pop("jev" if new else "judge", None)
path.write_text(yaml.safe_dump(cfg, sort_keys=False))
store = pathlib.Path("/root/.config/iaso")
store.mkdir(parents=True, exist_ok=True)
(store / f"{name}.json").write_text(json.dumps({"credential_env": "OPENROUTER_API_KEY",
                                                "env_file": "/root/.hermes/.env"}))
text = path.read_text()
assert "heygen" not in text and "typesafe/jev" not in text
print(f"judge ({name}): {FREE_JUDGE}, no paid model")
