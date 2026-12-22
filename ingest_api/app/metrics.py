"""Prometheus-метрики ingest-api (один процесс uvicorn, поэтому обычный registry)."""
from prometheus_client import Counter, Gauge, Histogram

HTTP_REQUESTS = Counter("ingest_http_requests_total", "HTTP-запросы", ["method", "path", "status"])
HTTP_DURATION = Histogram("ingest_http_request_duration_seconds", "Время обработки запроса", ["method", "path"],
                          buckets=(.005, .01, .025, .05, .1, .25, .5, 1, 2.5, 5, 10))
HTTP_INFLIGHT = Gauge("ingest_http_requests_in_progress", "Запросов в обработке")
RECORDS = Counter("ingest_records_total", "Записи: accepted - принято, rejected - не прошло валидацию",
                  ["shop_id", "entity", "result"])
STORE_DURATION = Histogram("ingest_store_write_duration_seconds", "Время записи в хранилище", ["store"],
                           buckets=(.005, .01, .025, .05, .1, .25, .5, 1, 2.5, 5, 10, 20))
STORE_ERRORS = Counter("ingest_store_errors_total", "Ошибки записи в хранилище", ["store"])
KAFKA_PUBLISHED = Counter("ingest_kafka_published_total", "События, опубликованные в Kafka", ["topic"])
AUTH_FAILURES = Counter("ingest_auth_failures_total", "Отказы авторизации", ["reason"])
SHOP_MISMATCH = Counter("ingest_shop_mismatch_total", "Запросы с чужим shop_id (403)")


def init_metrics() -> None:
    """Нулевая инициализация счётчиков ошибок: панели Grafana показывают 0, а не No data."""
    for store in ("postgres", "mongo", "kafka"):
        STORE_ERRORS.labels(store).inc(0)
    for reason in ("missing_token", "invalid_token", "missing_scope"):
        AUTH_FAILURES.labels(reason).inc(0)
    SHOP_MISMATCH.inc(0)
