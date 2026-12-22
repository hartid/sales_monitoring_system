import os


def _req(name: str) -> str:
    try:
        return os.environ[name]
    except KeyError:
        raise RuntimeError(f"Environment variable {name} is not set (define it in .env)") from None


KAFKA_BOOTSTRAP = _req("KAFKA_BOOTSTRAP")
TOPIC_EVENTS = _req("TOPIC_EVENTS")
TOPIC_RETRY = _req("TOPIC_RETRY")
GROUP_ID = _req("GROUP_ID")

CH_HOST = _req("CH_HOST")
CH_PORT = int(_req("CH_PORT"))
CH_USER = _req("CH_USER")
CH_PASSWORD = _req("CH_PASSWORD")
CH_DB = _req("CH_DB")

BATCH_SIZE = int(_req("BATCH_SIZE"))
POLL_TIMEOUT_SEC = float(_req("POLL_TIMEOUT_SEC"))
# События, для которых в ClickHouse ещё нет справочников (товар/магазин), уходят в retry-топик
RETRY_DELAY_SEC = float(_req("RETRY_DELAY_SEC"))
RETRY_MAX_AGE_HOURS = float(_req("RETRY_MAX_AGE_HOURS"))
DIM_CACHE_TTL_SEC = float(_req("DIM_CACHE_TTL_SEC"))
METRICS_PORT = int(_req("METRICS_PORT"))
LAG_PROBE_INTERVAL_SEC = float(_req("LAG_PROBE_INTERVAL_SEC"))
