# Отчёт об испытаниях от 22 декабря 2026 года

Проверена ветка codex/sales-portal на Windows, Python 3.14 и PostgreSQL 17. Команда python scripts/check.py --load выполнила 53 теста. Успешны 52, пропущен один, ошибок нет. Измерены строки Python в portal_api/app, ingest_api/app, streaming_service/app и shop_emulator/emulator.

Chromium работал с локальным HTTP-сервером и отдельной базой sales_qa. SMTP, ClickHouse и сетевой вызов Grafana заменены в тестах. Для Kafka и MongoDB использованы тестовые адаптеры. Реальный SQL витрин требует chdb. В этом окружении модуль отсутствует.

Нагрузка состоит из 300 запросов к пяти маршрутам в десяти потоках. Для короткого прогона приняты ноль ошибок и p95 до 2000 мс. Оба критерия выполнены. Замер не характеризует производительность рабочего кластера.

## Протокол pytest

| Набор | Успех | Пропуск | Ошибка |
|---|---:|---:|---:|
| test_dialects_roundtrip | 10 | 0 | 0 |
| test_grafana | 5 | 0 | 0 |
| test_guards | 2 | 0 | 0 |
| test_ingest_api | 6 | 0 | 0 |
| test_portal_api | 20 | 1 | 0 |
| test_portal_browser | 1 | 0 | 0 |
| test_review | 4 | 0 | 0 |
| test_streaming | 4 | 0 | 0 |

- test_portal_api / test_analytics_sql_on_clickhouse_engine_with_owner_isolation — пропуск

Покрытие строк измеряемых модулей Python — 76.4%.

## Нагрузка на портал с тестовым ClickHouse

| Потоки | Запросы | Ошибки | RPS | p50, мс | p95, мс | p99, мс |
|---|---|---|---|---|---|---|
| 10 | 300 | 0 | 163.76 | 53.95 | 107.01 | 176.77 |
