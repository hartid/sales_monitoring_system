"""Prometheus-метрики streaming-service (порт METRICS_PORT)."""
from prometheus_client import Counter, Gauge, Histogram

_DUR = (.005, .01, .025, .05, .1, .25, .5, 1, 2.5, 5, 10, 30)

CONSUMED = Counter("streaming_messages_consumed_total", "Сообщения, прочитанные из Kafka", ["topic"])
EVENTS = Counter("streaming_events_total", "Результат обработки событий: inserted, deferred, duplicate, invalid",
                 ["result"])
DROPPED = Counter("streaming_dropped_events_total", "Потерянные события: unparsable, invalid, expired", ["reason"])
ROWS_INSERTED = Counter("streaming_rows_inserted_total", "Строк записано в fact_sales")
INSERT_DURATION = Histogram("clickhouse_insert_duration_seconds", "Время вставки пачки в ClickHouse", ["table"], buckets=_DUR)
INSERT_ERRORS = Counter("clickhouse_insert_errors_total", "Ошибки вставки в ClickHouse", ["table"])
PROCESSING_ERRORS = Counter("processing_errors_total", "Ошибки обработки по стадиям", ["stage"])
BATCH_DURATION = Histogram("streaming_batch_duration_seconds", "Время обработки пачки целиком", ["worker"], buckets=_DUR)
BATCH_SIZE = Histogram("streaming_batch_size_messages", "Сообщений в пачке", ["worker"],
                       buckets=(1, 5, 10, 25, 50, 100, 250, 500, 1000))
LAST_BATCH = Gauge("streaming_last_successful_batch_timestamp_seconds", "Когда последний раз успешно обработана пачка", ["worker"])
LAG = Gauge("kafka_consumer_lag", "Отставание консьюмера (сообщений)", ["group", "topic", "partition"])
E2E_LATENCY = Histogram("streaming_e2e_latency_seconds",
                        "Задержка от публикации в Kafka (для retry - от первого получения) до записи в ClickHouse",
                        ["path"], buckets=(.5, 1, 2.5, 5, 10, 20, 30, 60, 120, 300, 600, 1800, 3600))
DIM_LOOKUP_DURATION = Histogram("streaming_dim_lookup_duration_seconds", "Время чтения справочников из ClickHouse", buckets=_DUR)


def init_metrics():
    """
    Инициализирует счётчики нулями при старте приложения.
    Благодаря этому Prometheus сразу начинает скрейпить эти метрики,
    и в Grafana панели показывают "0" вместо "No data".
    """
    # 1. Ошибки вставки в ClickHouse
    INSERT_ERRORS.labels(table="fact_sales").inc(0)
    
    # 2. Потерянные события (все возможные причины из описания метрики)
    for reason in ("unparsable", "invalid", "expired"):
        DROPPED.labels(reason=reason).inc(0)
        
    # 3. Ошибки обработки по стадиям (имена стадий совпадают с теми, что ставит main.py)
    for stage in ("kafka_consume", "dim_lookup", "clickhouse_insert", "kafka_retry_publish", "batch", "lag_probe"):
        PROCESSING_ERRORS.labels(stage=stage).inc(0)

    # 4. Результаты обработки событий (для полноты картины на других панелях)
    for result in ("inserted", "deferred", "duplicate", "invalid"):
        EVENTS.labels(result=result).inc(0)