"""Тесты читают настройки из корневого .env (с раскрытием ${VAR}), как и docker compose."""
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_env(path: Path) -> dict[str, str]:
    raw: dict[str, str] = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        raw[key.strip()] = re.split(r"\s+#", value, maxsplit=1)[0].strip()
    out: dict[str, str] = {}

    def expand(v: str, depth: int = 0) -> str:
        return re.sub(r"\$\{([A-Z0-9_]+)\}", lambda m: expand(raw[m.group(1)], depth + 1) if depth < 10 else "", v)

    for k, v in raw.items():
        out[k] = expand(v)
    return out


for _k, _v in load_env(ROOT / ".env").items():
    os.environ.setdefault(_k, _v)
# Имена переменных контейнеров, которые в compose отображаются из других ключей .env
_ALIASES = {"GROUP_ID": "STREAMING_GROUP_ID", "BATCH_SIZE": "STREAMING_BATCH_SIZE", "POLL_TIMEOUT_SEC": "STREAMING_POLL_TIMEOUT_SEC",
            "RETRY_DELAY_SEC": "STREAMING_RETRY_DELAY_SEC", "RETRY_MAX_AGE_HOURS": "STREAMING_RETRY_MAX_AGE_HOURS",
            "DIM_CACHE_TTL_SEC": "STREAMING_DIM_CACHE_TTL_SEC", "LAG_PROBE_INTERVAL_SEC": "STREAMING_LAG_PROBE_INTERVAL_SEC"}
for _dst, _src in _ALIASES.items():
    os.environ.setdefault(_dst, os.environ[_src])
# METRICS_PORT у разных сервисов разный; в тестах он не используется для запуска серверов
os.environ.setdefault("METRICS_PORT", os.environ["EMULATOR_METRICS_PORT"])
os.environ.setdefault("PORTAL_PORT", os.environ["PORTAL_PORT"])
