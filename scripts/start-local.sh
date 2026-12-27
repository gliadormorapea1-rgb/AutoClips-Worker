#!/usr/bin/env bash
set -Eeuo pipefail

AUTOCLIPS_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
YTDLBOT_ROOT="${YTDLBOT_ROOT:-$HOME/ytdlbot}"

fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
command -v podman >/dev/null 2>&1 || fail "Podman is required."
command -v podman-compose >/dev/null 2>&1 || fail "podman-compose is required."
command -v curl >/dev/null 2>&1 || fail "curl is required."
[[ -d "$YTDLBOT_ROOT/src" ]] || fail "Cannot find ytdlbot at $YTDLBOT_ROOT."
[[ -f "$YTDLBOT_ROOT/docker-compose.yml" ]] || fail "ytdlbot docker-compose.yml is missing."
[[ -f "$YTDLBOT_ROOT/.env" ]] || fail "ytdlbot .env is missing. Configure Telegram APP_ID, APP_HASH, BOT_TOKEN, OWNER first."
[[ -f "$AUTOCLIPS_ROOT/.env.example" ]] || fail "AutoClips .env.example is missing."

python - "$AUTOCLIPS_ROOT" "$YTDLBOT_ROOT" <<'PY'
import secrets
import shutil
import sys
from pathlib import Path

auto = Path(sys.argv[1])
bot = Path(sys.argv[2])

def read_env(path):
    values = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s and not s.startswith("#") and "=" in s:
                k, v = s.split("=", 1)
                values[k.strip()] = v.strip().strip('"').strip("'")
    return values

def write_env(path, values):
    lines = []
    seen = set()
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if s and not s.startswith("#") and "=" in s:
                k = s.split("=", 1)[0].strip()
                if k in values:
                    lines.append(f"{k}={values[k]}")
                    seen.add(k)
                    continue
            lines.append(line)
    for k, v in values.items():
        if k not in seen:
            lines.append(f"{k}={v}")
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    path.chmod(0o600)

auto_env = auto / ".env"
if not auto_env.exists():
    shutil.copy2(auto / ".env.example", auto_env)
a = read_env(auto_env)
api_key = a.get("AUTOCLIPS_API_KEY", "")
if not api_key or "REPLACE" in api_key or len(api_key) < 32:
    api_key = secrets.token_urlsafe(48)
signing = a.get("AUTOCLIPS_PREVIEW_SIGNING_KEY", "")
if not signing or "REPLACE" in signing or len(signing) < 32:
    signing = secrets.token_urlsafe(48)
write_env(auto_env, {
    "AUTOCLIPS_API_KEY": api_key,
    "AUTOCLIPS_PREVIEW_SIGNING_KEY": signing,
    "AUTOCLIPS_PUBLIC_API_BASE_URL": "",
    "AUTOCLIPS_DATA_DIR": "/opt/autoclips/data",
    "AUTOCLIPS_MAX_UPLOAD_MB": "2000",
    "AUTOCLIPS_MAX_SOURCE_SECONDS": "7200",
    "AUTOCLIPS_TARGET_SECONDS": "60",
})

bot_env = bot / ".env"
b = read_env(bot_env)
redis_password = b.get("REDIS_PASSWORD", "")
if not redis_password or "REPLACE" in redis_password:
    redis_password = secrets.token_urlsafe(32)
write_env(bot_env, {
    "REDIS_PASSWORD": redis_password,
    "CELERY_BROKER_URL": f"redis://:{redis_password}@redis:6379/0",
    "CACHE_REDIS_URL": f"redis://:{redis_password}@redis:6379/1",
    "TASK_REDIS_URL": f"redis://:{redis_password}@redis:6379/1",
    "AUTOCLIPS_API_URL": "http://autoclips:8000",
    "AUTOCLIPS_API_KEY": api_key,
    "DEMO_MODE": "false",
    "WORKER_CONCURRENCY": "1",
    "WORKER_QUEUES": "downloads",
})

override = bot / "docker-compose.override.yml"
if not override.exists():
    override.write_text("""services:
  redis:
    command:
      - redis-server
      - --requirepass
      - ${REDIS_PASSWORD:?Set REDIS_PASSWORD in .env}
      - --appendonly
      - "yes"
      - --appendfsync
      - always
      - --maxmemory-policy
      - noeviction
  worker:
    networks:
      - default
      - autoclips-net
networks:
  autoclips-net:
    external: true
    name: autoclips-net
""", encoding="utf-8")
    override.chmod(0o600)

print("Local secrets generated and .env files secured (chmod 600).")
PY

python "$AUTOCLIPS_ROOT/integrations/ytdlbot/install_autoclips_integration.py" "$YTDLBOT_ROOT"

if ! podman network exists autoclips-net >/dev/null 2>&1; then
  podman network create autoclips-net >/dev/null
fi

printf '\nStarting AutoClips Worker with rootless Podman...\n'
(cd "$AUTOCLIPS_ROOT" && podman-compose up -d --build)

printf '\nStarting ytdlbot services (Redis, bot, worker; Flower is intentionally excluded)...\n'
(cd "$YTDLBOT_ROOT" && podman-compose up -d --build redis ytdl worker)

printf '\nAutoClips health check:\n'
for attempt in $(seq 1 30); do
  if curl --silent --fail http://127.0.0.1:8000/health; then
    printf '\n'
    break
  fi
  sleep 2
done

printf '\nAutoClips containers:\n'
(cd "$AUTOCLIPS_ROOT" && podman-compose ps)
printf '\nytdlbot containers:\n'
(cd "$YTDLBOT_ROOT" && podman-compose ps)
printf '\nOpen http://127.0.0.1:8000/portal\n'
printf 'Telegram command: /clip-confirm https://DIRECT-AUTHORIZED-VIDEO-URL/video.mp4\n'
