# Система мониторинга продаж

## Lite для Windows и демонстрация больших данных

[Скачать SalesMonitorLite.exe](https://github.com/hartid/sales_monitoring_system/releases/download/v1.2.0/SalesMonitorLite.exe). Требования те же, что у полной версии ниже. Включён плагин Grafana ClickHouse 4.26.0 с лицензией в архиве плагина. Лаунчер проверяет получение снимка Grafana.

1. Остановите предыдущий запуск в Docker Desktop, сохранив тома. Запускайте только одну версию. Lite использует базы старого EXE в sales-monitor-desktop. Проект sales-monitoring из терминала хранит данные отдельно.
2. Запустите Lite и дождитесь открытия портала. Адрес сохранён в %LOCALAPPDATA%\SalesMonitor\Lite\addresses.txt.
3. Под администратором откройте «Профиль». На чистой демобазе Lite кнопка «Добавить 100 000 продаж» однократно загружает заказы за последние семь дней. Подождите 30–60 секунд и заново откройте «Обзор продаж». Кнопка Grafana доступна здесь администратору и аналитику. Для отдельного учебного архива вернитесь в профиль. Проверьте свободное место на диске Docker (минимум 3 ГиБ) и нажмите «Создать до 1 ГиБ без сжатия». Оставьте страницу открытой. Генерацию можно остановить после очередной партии из 250 тысяч строк и продолжить позднее.
4. Для защиты выберите «Печать / PDF». Размеры активных частей таблиц берутся из system.parts. Учебная история demo_history за 2023–2024 годы показана отдельно с выручкой по каналам. Она не меняет рабочие дашборды. В тесте порог достигнут за 72 партии (18 млн строк). Размер на диске зависит от сжатия.

Lite не запускает Kafka, Airflow и потоковую обработку. Для свежей базы предусмотрены демонстрационные продажи.

## Запуск в Windows

[Скачать SalesMonitor.exe](https://github.com/hartid/sales_monitoring_system/releases/download/v1.0.0/SalesMonitor.exe) и открыть двойным щелчком. Нужны Windows 10/11 x64, .NET Framework 4.8, Docker Desktop в режиме Linux и интернет при первой сборке. Приложение без цифровой подписи. Git для запуска не требуется.

Если портал уже отвечает на 8100, откроется существующий экземпляр. Иначе создаётся отдельный проект Docker Compose sales-monitor-desktop со своими томами. Адреса и настройки находятся в %LOCALAPPDATA%\SalesMonitor\v1. При занятом порте будет выбран следующий свободный. Закрытие браузера оставляет контейнеры запущенными. Остановить их можно через Docker Desktop.

Для сборки из исходников выполните в PowerShell ./launcher/build.ps1 из корня репозитория. Сборка использует файлы проекта из Git HEAD. При сбое Grafana проверьте docker compose logs --tail=50 viewer-init grafana в каталоге проекта. Портал может работать без снимков.


Сквозной пайплайн: **эмулятор магазинов → ingest-api → PostgreSQL / MongoDB / Kafka → streaming-service → ClickHouse → Grafana**,
плюс **Airflow** (суточная выгрузка справочников в ClickHouse) и **Prometheus + Grafana** для технического мониторинга всей системы.

```
shop-emulator ──POST──▶ ingest-api ─┬─ shops, clients, sellers ─▶ PostgreSQL ─┐
 (3 формата)           (нормализация)├─ products ───────────────▶ MongoDB ─────┼─▶ Airflow (раз в сутки) ─▶ dim_* ┐
                                     └─ sales-events ───────────▶ Kafka ───────┐                                    ├▶ ClickHouse ─▶ Grafana
                                                                    streaming-service (дедуп + обогащение) ─▶ fact_sales ┘  (marts)
```

## Запуск (одна команда)

```bash
docker compose up --build
```

Все настройки лежат в файле **`.env`** (в compose и в коде значений по умолчанию нет: если переменной нет в `.env`, запуск остановится с понятной ошибкой).

Нужны Docker + Docker Compose v2 и доступ в интернет при первом запуске (образы, плагин ClickHouse для Grafana).

| Сервис | Адрес | Доступ |
| --- | --- | --- |
| Портал и снимки Grafana | http://localhost:8100 | Учётная запись портала |
| **portal-api** (регистрация, JWT, роли, Swagger) | http://localhost:8100/docs | admin@example.com / Admin#Sales2026 |
| Почта (Mailpit: все письма портала и алертов) | http://localhost:8025 | — |
| Alertmanager | http://localhost:9093 | — |
| Prometheus (метрики, алерты) | http://localhost:9090 | — |
| Airflow (DAG `sync_dimensions_daily`) | http://localhost:8080 | admin / admin |
| ingest-api, Swagger | http://localhost:8000/docs | API-токен |
| ClickHouse HTTP | http://localhost:8123 | sales / sales_pass |

Сразу после старта эмулятор заливает историю за 7 дней (около 3 секунд, ≈140 тыс. событий на 3 магазина, прогресс виден на дашборде System Health).
Первые данные в Grafana появляются через 2–4 минуты: пока Airflow не выполнил первый запуск DAG, в ClickHouse нет справочников,
и события ждут в `sales-events-retry` (повтор раз в минуту). Дальше задержка «приём события → витрина» около минуты.

Полный сброс: `docker compose down -v`.

## Расписание эмулятора

1. **Старт**: полная загрузка справочников (shops, sellers, clients, products).
2. **Backfill**: быстрая загрузка истории заказов за `BACKFILL_DAYS` дней (по умолчанию 7) в «виртуальном времени»: шаг 15 минут, пачки по 500 событий.
   Генерация детерминирована (seed = магазин + слот времени), поэтому **перезапуск эмулятора не удваивает историю**: те же `event_id`/`order_id`/время схлопываются в ClickHouse.
3. **Обычный режим** (после завершения backfill):

| Что | Как часто | Переменная |
| --- | --- | --- |
| `shops`, `clients`, `sellers`, `products` | раз в сутки (≈10% записей изменено + новые) | `MASTER_INTERVAL_SEC` (86400) |
| `sales-events` | каждую минуту, с часовой и недельной сезонностью | `EVENTS_INTERVAL_SEC` (60) |

Остальные параметры: см. `.env` (`BACKFILL_DAYS`, `ORDERS_PER_MINUTE`, число магазинов, доли дублей / опоздавших / некорректных событий).
`BACKFILL_DAYS=0` отключает историю. Пример: `BACKFILL_DAYS=30 EVENTS_INTERVAL_SEC=10 docker compose up --build`.

Жизненный цикл заказа: `order_created` → (через интервал) `order_paid` → иногда `order_cancelled` / `order_returned`.

## «Разные виды» запросов

Каждый магазин присылает данные в своём формате (эмулятор: `shop_emulator/emulator/dialects.py`), `ingest-api` приводит их к единому виду
(`ingest_api/app/normalize.py`):

| Магазин | Формат |
| --- | --- |
| 1 | канонический из ТЗ; `Authorization: Bearer`; `{"shop_id":1,"items":[...]}` |
| 2 | camelCase, вложенные объекты (`customer.id`), время в epoch, суммы строками, `X-API-Key`, `{"shopId":2,"data":[...]}` |
| 3 | русские синонимы (`fio`, `mail`, `tier`), обёртки `{"order": {...}}`, даты `ДД.ММ.ГГГГ`, `"1 299,00"`, скидка `"10%"`, голый массив |

Нормализатор понимает snake/camel/kebab-регистр, синонимы полей, вложенность, разные форматы дат и чисел, словесные статусы
(`PAID`, `оплачен`, …) и способы оплаты. Реальный магазин подключается так же: токен + POST.

Правила приёма: токен обязателен (scopes `ingest:master`, `ingest:orders`); `shop_id` в теле или записях должен совпадать с токеном, иначе **403**;
невалидные записи отклоняются (**422**, либо в ответе `rejected`/`errors`) и никуда не сохраняются; события с корректной структурой уходят в Kafka с ключом `order_id`.
Записи справочников идемпотентны (upsert, обновление только если `updated_at` новее).

DEV-токены для эмулятора создаются по `TOKEN_TEMPLATE` и `SHOPS_COUNT` из `.env` (по умолчанию `shop-1-token` … `shop-3-token`; в БД хранится только sha256; создаются при первой инициализации тома PostgreSQL). Магазины, одобренные через portal-api, получают собственные API-ключи (`smk_...`). Пример:

```bash
curl -X POST localhost:8000/api/v1/ingest/clients -H 'Authorization: Bearer shop-1-token' \
  -H 'Content-Type: application/json' \
  -d '{"shop_id":1,"items":[{"client_id":1,"full_name":"Иван Петров","email":"i@p.ru","city":"Казань","segment":"vip","updated_at":"2026-12-20T10:00:00Z"}]}'
```

Эндпоинты: `POST /api/v1/ingest/{shops,clients,sellers,products,orders}`, `GET /health`.

## Что хранится где

* **PostgreSQL**: `shops`, `clients`, `sellers`, `api_tokens`, `users` (схема: `postgres/init/01_schema.sql`).
* **MongoDB**: `sales.products` (уникальный индекс `(shop_id, product_id)`).
* **Kafka**: `sales-events` (3 партиции), `sales-events-retry` (события, для которых ещё нет справочников).
* **ClickHouse** (`clickhouse/init`): только `dim_shop`, `dim_client`, `dim_seller`, `dim_product`, `dim_date`, `fact_sales` и витрины
  `mart_daily_shop`, `mart_daily_product`, `mart_daily_seller`, `mart_daily_segment`. Сырых (raw) таблиц нет; события, которые не удалось
  обработать (невалидные, без справочников дольше `RETRY_MAX_AGE_HOURS`=72 ч), в ClickHouse не попадают, а логируются.

### fact_sales

Одна строка на позицию заказа и событие. Формулы: `revenue = qty·price·(1−discount)`, `cost = qty·cost_price`,
`commission = revenue·commission_rate`, `profit = revenue − cost − commission`.

| status | qty и суммы |
| --- | --- |
| `created` | qty как в заказе, суммы = 0 (деньги ещё не признаны) |
| `paid` | положительные |
| `cancelled`, `returned` | отрицательные (сторно оплаты) |

Выручка признаётся при оплате; поэтому эмулятор отменяет и возвращает только оплаченные заказы. Дубли событий схлопывает
`ReplacingMergeTree` (витрины читают `FINAL`). Заказов в витринах = число уникальных `order_id` со статусом `paid`; средний чек = оплаченная выручка / заказы.
Витрины — обновляемые материализованные представления (`REFRESH EVERY 30 SECOND`).

### streaming-service

Читает `sales-events`, дедуплицирует по `event_id`, берёт из `dim_product` себестоимость и из `dim_shop` комиссию, считает строки `fact_sales` и пишет пачкой.
Оффсет коммитится после успешной вставки (at-least-once; повторы безвредны). Нет товара/магазина в измерениях → событие уходит в
`sales-events-retry` и повторяется раз в минуту, пока Airflow не подвезёт справочники.

### Airflow: `sync_dimensions_daily` (`@daily`)

`wait_for_sources` (ждёт, пока магазины пришлют справочники) → параллельно `sync_shops / sync_clients / sync_sellers / sync_products` → `quality_checks`
(сверка количества ключей в `dim_*` с PostgreSQL/MongoDB). Первый запуск стартует сразу после подъёма Airflow; руками: *Trigger DAG*.

## Мониторинг (Prometheus + Grafana)

Дашборд **System Health (технический)**: 8 секций, около 70 панелей, обновление каждые 15 с.

| Секция | Что показывает |
| --- | --- |
| Состояние системы | цели UP/DOWN, HTTP-пробы, активные алерты, свежесть `fact_sales`, Kafka lag и retry-очередь, статус DAG |
| Нагрузка на сервисы | CPU, память, сеть, диск по контейнерам (docker-exporter), CPU/RSS Python-процессов, uptime и перезапуски |
| ingest-api | RPS по кодам ответа, p50/p95/p99, записи принято/отклонено по сущностям, время записи в PostgreSQL/MongoDB/Kafka, ошибки хранилищ, отказы авторизации, чужой `shop_id` |
| Kafka и streaming | lag по топикам, поток сообщений, результат обработки (inserted/deferred/duplicate/invalid), p95 вставки в ClickHouse, сквозная задержка Kafka → ClickHouse, ошибки и потери |
| ClickHouse | запросы, вставленные/слитые строки, неуспешные запросы, память, соединения, число кусков в партиции, свежесть данных, обновление витрин |
| Airflow | статус и длительность запусков DAG и задач, давность успеха, heartbeat планировщика, ошибки импорта DAG, сверка источников и `dim_*` |
| PostgreSQL и MongoDB | up, соединения, транзакции, строки, операции |
| Эмулятор | отправлено записей, HTTP-ответы, отклонения, шум, прогресс backfill |

Источники метрик:

| Источник | Метрики |
| --- | --- |
| ingest-api, streaming-service, shop-emulator | `/metrics` (prometheus_client): `ingest_*`, `clickhouse_insert_errors_total`, `clickhouse_insert_duration_seconds`, `processing_errors_total`, `kafka_consumer_lag`, `streaming_*`, `emulator_*` |
| pipeline-exporter | состояние DAG и задач из БД Airflow, свежесть `fact_sales`, `clickhouse_mart_refresh_*`, `sales_source_rows` / `sales_dim_rows` |
| Airflow | statsd → statsd-exporter (`airflow_ti_finish_total`, `airflow_scheduler_heartbeat`, `airflow_executor_*`, длительности) |
| ClickHouse | встроенный экспортёр `:9363` |
| PostgreSQL, MongoDB, Kafka | postgres-exporter, mongodb-exporter, kafka-exporter |
| Контейнеры | docker-exporter (Docker API через `/var/run/docker.sock`): CPU, память, сеть, диск, uptime, перезапуски; работает в Linux, Docker Desktop и WSL2 |
| Доступность | blackbox-exporter: ingest-api, Airflow, Grafana, ClickHouse |

Правила алертов: `monitoring/prometheus/alerts.yml` (26 правил, у каждого есть метки `severity` и `service`: сервис недоступен, 5xx и задержки ingest-api, ошибки записи в ClickHouse,
lag Kafka, потеря событий, устаревание данных и витрин, падение DAG, CPU/память, число кусков в ClickHouse). Сработавшие алерты видны на дашборде, в Prometheus и приходят письмами (см. ниже).

## Алерты на почту (Alertmanager)

Prometheus → Alertmanager → **alert-notifier** → письмо на `ALERT_EMAIL_TO` из `.env` (можно несколько адресов через запятую).
Одно письмо на один алерт. Заголовок: цветной квадрат и `ALERT_EMAIL_TITLE`:

| Заголовок | Когда |
| --- | --- |
| 🟥 Sales_Monitoring_System AlertManager | алерт `critical` |
| 🟨 Sales_Monitoring_System AlertManager | алерт `warning` |
| 🟩 Sales_Monitoring_System AlertManager | проблема решилась (resolved) |

В теле письма: **Summary** (описание проблемы), **Time** (время возникновения; для зелёного письма время разрешения; часовой пояс `TIMEZONE`), **Service** (сервис, на котором проблема), **Type** (`critical` / `warning`), **ID** (fingerprint алерта: у письма «проблема» и «решено» он совпадает).

* По умолчанию SMTP указывает на **Mailpit**: письма не уходят наружу, а видны на http://localhost:8025. Для реальной почты задайте `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY` (`none` / `starttls` / `ssl`), `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` и `ALERT_EMAIL_TO` в `.env` и перезапустите: `docker compose up -d`.
* Если письмо не отправилось, alert-notifier возвращает ошибку, Alertmanager повторяет доставку, растёт метрика `alert_notifier_emails_total{result="failed"}` (алерт `AlertNotifierSendFailures`).
* Prometheus и Alertmanager не читают переменные окружения, поэтому их конфиги собираются из шаблонов `monitoring/templates/*.tmpl` сервисом `config-renderer` (подставляет значения из `.env`, при отсутствии переменной останавливает запуск).
* Быстрая проверка: `curl -XPOST localhost:9093/api/v2/alerts -H 'Content-Type: application/json' -d '[{"labels":{"alertname":"Test","severity":"critical","service":"demo"},"annotations":{"summary":"Проверка почты"}}]'`

## portal-api: пользователи, JWT, роли

Swagger: http://localhost:8100/docs. Таблицы `portal_*` создаются сервисом при старте (миграция идемпотентна).

**Роли и доступ**

| Роль | Что может |
| --- | --- |
| `admin` | 4 вкладки: **Пользователи**, **Магазины**, **все дашборды**, **тех дашборды** |
| `analyst` | все бизнес-дашборды по всем магазинам (технические недоступны) |
| `shop_owner` | дашборды только своих магазинов; кнопка «Зарегистрировать магазин» есть только у этой роли |
| `tech` | технические дашборды |

`GET /api/auth/me` возвращает `menu` (какие вкладки показывать) и `can_register_shop`. `admin` и `tech` создаются при старте из `DEFAULT_ADMIN_*` / `DEFAULT_TECH_*` (по умолчанию `admin@example.com` / `Admin#Sales2026` и `tech@example.com` / `Tech#Sales2026`). Смените пароль: `POST /api/auth/change-password`.

**Регистрация пользователя**
1. `POST /api/auth/register`: почта, пароль (≥ 8 символов, буквы и цифры), желаемая роль (`shop_owner` или `analyst`), обоснование. Заявка получает статус `pending`, администратору (`ADMIN_NOTIFY_EMAIL`) уходит письмо.
2. Администратор во вкладке «Пользователи» (`GET /api/admin/users`, новые заявки сверху) открывает карточку и выбирает: `POST /api/admin/users/{id}/approve` или `/reject` (с причиной): пользователю приходит письмо об одобрении или отказе. После отказа можно подать заявку повторно.
3. Действующему пользователю доступ можно отозвать: `POST /api/admin/users/{id}/revoke`. Выданные JWT перестают работать сразу (статус проверяется в БД на каждый запрос).
4. Вход: `POST /api/auth/login` → `access_token` (`JWT_ACCESS_TTL_MINUTES`) и `refresh_token` (`JWT_REFRESH_TTL_DAYS`); `POST /api/auth/refresh`. Защита от подбора: после `LOGIN_MAX_ATTEMPTS` неудачных попыток вход блокируется на `LOGIN_LOCK_MINUTES`.

**Регистрация магазина**
1. `shop_owner`: `POST /api/shops` (название, описание), список своих магазинов: `GET /api/shops`.
2. Администратор во вкладке «Магазины» (`GET /api/admin/shops`): `POST /api/admin/shops/{id}/approve` выдаёт `shop_id` (с `SHOP_ID_START`) и создаёт API-ключ, который приходит **на почту владельца** (в БД хранится только sha256; ключ сразу работает в ingest-api как `Authorization: Bearer <API_key>`). Если письмо не ушло, одобрение откатывается, чтобы ключ не потерялся. `.../reject`: письмо с отказом. `.../revoke`: ключ перестаёт работать, владельцу уходит письмо.
3. Владелец может перевыпустить ключ: `POST /api/shops/{id}/rotate-key` (новый ключ приходит на почту, старый отзывается).

**Дашборды**
* `GET /api/dashboards` возвращает дашборды, доступные роли (`?kind=business|tech`). Для `admin` / `analyst` / `tech` в ответе есть `grafana_url`.
* Данные бизнес-дашбордов отдаёт `GET /api/analytics/{overview,top-products,categories,brands,shops,segments,sellers}` (фильтры `date_from`, `date_to`, `shop_ids`, `brand`, `category`). Для `shop_owner` фильтр по его действующим магазинам применяется **на сервере**: чужой `shop_id` даёт 403, подменить фильтр в запросе нельзя. Поэтому прямой ссылки на Grafana у `shop_owner` нет: Grafana не умеет ограничивать данные по пользователю портала.
* Порт Grafana (`GRAFANA_PUBLISH_PORT`) даёт доступ ко всем данным по логину Grafana. В продакшене закройте его снаружи и держите за reverse proxy.

Метрики portal-api (`portal_http_*`, `portal_auth_events_total`, `portal_emails_total`, `portal_admin_decisions_total`) собирает Prometheus.

## Тесты

```bash
pip install pytest fastapi httpx "psycopg[binary,pool]" pymongo confluent-kafka clickhouse-connect prometheus-client pyjwt argon2-cffi email-validator
python -m pytest tests -q
# тесты portal-api работают на реальном PostgreSQL (иначе пропускаются); chdb (pip install chdb) включает проверку SQL аналитики:
TEST_PG_DSN=postgresql://user:pass@127.0.0.1:5432/sales_test python -m pytest tests -q
```
Настройки для тестов читаются из `.env` (`tests/conftest.py`).

Проверяют: все 3 формата магазинов → канонический вид, отклонение некорректных событий, детерминизм backfill, 403 на чужой `shop_id`, права токена, HTTP-слой `ingest-api` и логику `streaming-service` (дедуп, обогащение, retry-очередь, ошибки вставки) на заглушках БД/Kafka/ClickHouse.

## Отличия от ТЗ и допущения

* `shops` приходят в `POST /ingest/shops` (по вашей постановке; в ТЗ их создаёт администратор). Тело: `name`, `commission_rate`, `currency`.
* Инкрементальность Airflow считается по серверному `ingested_at` (время записи в источник, запас 10 минут), а не по `updated_at`:
  запись с «старым» `updated_at` от другого магазина не потеряется. Повторные выгрузки безопасны.
* В ключ сортировки `fact_sales` добавлен `status` (после `line_no`), чтобы строки `created`/`paid` с одинаковым временем не схлопнулись.
* `ingest-api` работает в одном процессе uvicorn, чтобы метрики `/metrics` были согласованными (при горизонтальном масштабировании нужен multiprocess-режим prometheus_client).

## Диагностика мониторинга

* **Панели контейнеров пустые** (CPU, память, сеть, диск, uptime, перезапуски): метрики берёт `docker-exporter` из Docker API. Проверьте `docker compose logs docker-exporter`
  и `curl localhost:9090/api/v1/query?query=docker_exporter_up` (должно быть 1). В WSL нужен доступ к `/var/run/docker.sock`
  (Docker Desktop: включите WSL integration для вашего дистрибутива).
* **Алерт TargetDown**: открыть http://localhost:9090/targets, найти цель в состоянии DOWN и посмотреть `docker compose logs <сервис>`.
  Для `airflow-statsd` причиной была ошибка в `monitoring/statsd/mapping.yml` (контейнер падал при старте); исправлено.
* После правки конфигов мониторинга: `docker compose up -d --build --remove-orphans && docker compose restart prometheus statsd-exporter`
  (bind-mount конфигурации сам по себе контейнер не перезапускает; дашборды Grafana подхватываются автоматически за ~30 секунд).

## Веб-портал

[Роли, запуск, выгрузки и протокол испытаний](docs/portal.md). В существующий .env добавьте уникальные RENDER_TOKEN и GRAFANA_VIEWER_PASSWORD до запуска Compose. Поле grafana_url содержит защищённый путь API к снимку.

## Контроль качества

[Сценарии приёмки](docs/02-use-cases.md) · [Спринт](docs/05-sprint-1.md) · [Разработка и ревью](docs/07-development.md) · [Отчёт об испытаниях](docs/09-test-report.md) · [Журнал замечаний](docs/10-issues.md)

Единая команда проверки — `python scripts/check.py`. Профиль `--load` требует отдельную тестовую PostgreSQL.
