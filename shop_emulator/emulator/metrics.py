"""Prometheus-метрики эмулятора (порт METRICS_PORT)."""
from prometheus_client import Counter, Gauge, Histogram

HTTP_REQUESTS = Counter("emulator_http_requests_total", "Запросы эмулятора в ingest-api",
                        ["shop_id", "endpoint", "status"])
HTTP_DURATION = Histogram("emulator_http_request_duration_seconds", "Время ответа ingest-api", ["endpoint"],
                          buckets=(.01, .025, .05, .1, .25, .5, 1, 2.5, 5, 10, 30))
RECORDS_SENT = Counter("emulator_records_sent_total", "Записей отправлено", ["shop_id", "endpoint", "phase"])
RECORDS_REJECTED = Counter("emulator_records_rejected_total", "Записей отклонено ingest-api", ["shop_id", "endpoint"])
SEND_ERRORS = Counter("emulator_send_errors_total", "Ошибки отправки (сеть, 5xx, исчерпаны попытки)",
                      ["shop_id", "endpoint"])
EVENTS_GENERATED = Counter("emulator_events_generated_total", "Сгенерировано событий заказов",
                           ["shop_id", "event_type", "phase"])
NOISE = Counter("emulator_noise_events_total", "Внесённый «грязный» шум", ["shop_id", "kind"])
BACKFILL_PROGRESS = Gauge("emulator_backfill_progress_ratio", "Прогресс загрузки истории 0..1", ["shop_id"])
BACKFILL_RUNNING = Gauge("emulator_backfill_running", "1, пока идёт загрузка истории")
LAST_MASTER_LOAD = Gauge("emulator_last_master_load_timestamp_seconds", "Время последней отправки справочников",
                         ["shop_id"])
LAST_EVENTS_TICK = Gauge("emulator_last_events_tick_timestamp_seconds", "Время последнего тика событий", ["shop_id"])
