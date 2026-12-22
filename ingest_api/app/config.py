import os


def _req(name: str) -> str:
    try:
        return os.environ[name]
    except KeyError:
        raise RuntimeError(f"Environment variable {name} is not set (define it in .env)") from None


PG_DSN = _req("PG_DSN")
MONGO_URI = _req("MONGO_URI")
MONGO_DB = _req("MONGO_DB")
KAFKA_BOOTSTRAP = _req("KAFKA_BOOTSTRAP")
TOPIC_EVENTS = _req("TOPIC_EVENTS")
