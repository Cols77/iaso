#!/usr/bin/env bash
# Prepare one contestant container (A stock Hermes, B Hermes + IASO). Run from ~/pilot.
# usage: prepare-arm.sh WAVE A|B
# env: MODEL (free OpenRouter id), SEED_DIR (a repository to put in /app instead of the image's),
#      KIT (where wheel/, hermes-agent.id live), KEY (the owner-placed OpenRouter key file).
set -euo pipefail
umask 077
cd ~/pilot
wave=${1:?wave}; arm=${2:?A or B}
[[ $wave =~ ^[a-z0-9][a-z0-9-]{0,24}$ && $arm =~ ^[AB]$ ]]
here=$(cd "$(dirname "$0")" && pwd)
kit=${KIT:-results/waves/hermes-free/protocol}
key=${KEY:-results/waves/hermes-free/private/openrouter.key}
test -s "$key"
root=results/waves/$wave/arms/$arm
name=pilot-$wave-arm-${arm,,}
mkdir -p "$root"
model=${MODEL:-nvidia/nemotron-3.5-super-vl:free}
docker create --name "$name" --network pilot-agents --cpus 1 --memory 4g --pids-limit 512 \
  --env HTTPS_PROXY=http://hermes-egress:3128 --env HTTP_PROXY=http://hermes-egress:3128 \
  --env ALL_PROXY=http://hermes-egress:3128 --env NO_PROXY=localhost,127.0.0.1 \
  "$(cat "$kit/hermes-agent.id")" sleep infinity >/dev/null
docker start "$name" >/dev/null
if [[ -n ${SEED_DIR:-} ]]; then
  docker exec "$name" bash -ec 'find /app -mindepth 1 -delete'
  docker cp "$SEED_DIR/." "$name:/app"
fi
docker exec -w /app "$name" bash -ec '
  mkdir -p /round-budget
  git init -q -b main
  git config --global user.name Contestant
  git config --global user.email contestant@example.invalid
  git add -A
  git commit -q --allow-empty -m "Initial task workspace"
  git rev-parse HEAD' >"$root/fixture-commit"
# Same Hermes profile in both arms: the free model, free fallbacks only (owner 2026-12-06).
cfg=$(mktemp); trap 'rm -f "$cfg"' EXIT
cat >"$cfg" <<YAML
model:
  provider: openrouter
  base_url: https://openrouter.ai/api/v1
  default: $model
fallback_providers:
- provider: openrouter
  model: nvidia/nemotron-3.5-super-vl:free
- provider: openrouter
  model: google/gemma-4-31b-it:free
YAML
docker cp "$cfg" "$name:/root/.hermes/config.yaml"
docker cp "$key" "$name:/tmp/k"
docker exec "$name" bash -ec 'printf "OPENROUTER_API_KEY=%s\n" "$(cat /tmp/k)" > /root/.hermes/.env; chmod 600 /root/.hermes/.env; rm /tmp/k'
# Count every Hermes launch (agent turns and IASO helpers) and give each one-shot a usage file.
docker cp "$here/hermes-wrapper.sh" "$name:/tmp/hermes-wrapper"
docker exec "$name" bash -ec 'mv /root/.local/bin/hermes /root/.local/bin/hermes-real; install -m 755 /tmp/hermes-wrapper /root/.local/bin/hermes; rm /tmp/hermes-wrapper'
if [[ $arm == B ]]; then
  wheel=$(find "$kit/wheel" -maxdepth 1 -name 'iaso-*.whl' -print -quit)
  docker network connect bridge "$name"
  docker cp bin/uv "$name:/tmp/uv"
  docker cp "$wheel" "$name:/tmp/${wheel##*/}"
  docker exec -w /app "$name" env -u HTTPS_PROXY -u HTTP_PROXY -u ALL_PROXY bash -ec '
    /tmp/uv venv --python 3.12 /opt/iaso
    /tmp/uv pip install --python /opt/iaso/bin/python /tmp/iaso-*.whl pytest==8.3.5
    ln -sf /opt/iaso/bin/iaso /usr/local/bin/iaso
    /opt/iaso/bin/iaso init
    /opt/iaso/bin/iaso hosts install hermes
    hermes-real plugins enable iaso
    /opt/iaso/bin/iaso hosts status hermes
    /opt/iaso/bin/python - "'"$model"'" <<PY
import pathlib, sys, yaml
path = pathlib.Path(".iaso/config.yaml")
cfg = (yaml.safe_load(path.read_text()) if path.exists() else {}) or {}
u = cfg.setdefault("understand", {})
u["dispatch"] = "hermes"
u["parallel_calls"] = 1
u["levels"] = dict.fromkeys(("haiku", "sonnet", "opus", "fable"), sys.argv[1])
u["paid_fallback"] = False   # owner 2026-12-06: free models only (report-b2546e5d)
path.write_text(yaml.safe_dump(cfg, sort_keys=False))
PY
    rm -f /tmp/iaso-*.whl /tmp/uv' >"$root/iaso-install.log" 2>&1
  docker network disconnect bridge "$name"
  docker cp "$here/judge-setup.py" "$name:/tmp/judge-setup.py"
  docker exec -w /app "$name" /opt/iaso/bin/python /tmp/judge-setup.py | tee -a "$root/iaso-install.log"
  docker exec -w /app "$name" bash -c '/opt/iaso/bin/iaso judge status --probe 2>/dev/null || /opt/iaso/bin/iaso jev status --probe' 2>&1 | tee "$root/judge-status.log" || :
  docker exec -w /app "$name" bash -ec 'git add -A .iaso AGENTS.md 2>/dev/null || git add -A .iaso; git commit -q -m "iaso adopted" || :'
fi
docker exec "$name" bash -ec '
  hermes-real --version | head -1
  grep -c "^OPENROUTER_API_KEY=" /root/.hermes/.env
  ! grep -q deepseek /root/.hermes/config.yaml
  test ! -e /var/run/docker.sock && test ! -e /tests && test ! -e /solution && test ! -e /logs/verifier
  ! command -v claude && ! command -v codex' | tee "$root/preflight.log"
docker exec "$name" cat /root/.hermes/config.yaml >"$root/hermes-config.yaml"
