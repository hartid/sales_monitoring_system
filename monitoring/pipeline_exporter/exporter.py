"""pipeline-exporter: метрики состояния конвейера, которые нельзя получить из самих сервисов.

  * Airflow: состояние DAG и задач читается из БД метаданных Airflow (последний запуск, давность успеха,
    длительность, число запусков по состояниям, ошибки импорта DAG);
  * ClickHouse: свежесть fact_sales, размеры таблиц, состояние обновления витрин (system.view_refreshes);
  * источники: число записей в PostgreSQL/MongoDB для сверки с dim_* (контроль синхронизации справочников).

Каждая секция собирается независимо: сбой одной (например, БД недоступна) не ломает остальные,
а выражается в `pipeline_exporter_section_up{section} = 0`.
"""
from __future__ import annotations

import logging
import os
import time
from contextlib import closing
from datetime import datetime, timezone

import clickhouse_connect
import psycopg2
from prometheus_client import REGISTRY, start_http_server
from prometheus_client.core import GaugeMetricFamily
from pymongo import MongoClient

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("pipeline-exporter")

def _req(name: str) -> str:
    try:
        return os.environ[name]
    except KeyError:
        raise RuntimeError(f"Environment variable {name} is not set (define it in .env)") from None


AIRFLOW_DSN = _req("AIRFLOW_DB_DSN")
PG_DSN = _req("PG_DSN")
MONGO_URI = _req("MONGO_URI")
MONGO_DB = _req("MONGO_DB")
CH = dict(host=_req("CH_HOST"), port=int(_req("CH_PORT")), username=_req("CH_USER"),
          password=_req("CH_PASSWORD"), database=_req("CH_DB"))
PORT = int(_req("PORT"))

DAG_STATES = ("queued", "running", "success", "failed")
TASK_STATES = ("success", "running", "failed", "upstream_failed", "up_for_retry", "queued", "skipped", "none")
DIM_TABLES = {"dim_shop": "shops", "dim_client": "clients", "dim_seller": "sellers", "dim_product": "products"}


def ts(dt: datetime | None) -> float:
    return dt.timestamp() if dt else 0.0


class PipelineCollector:
    def __init__(self):
        self._ch = None

    # ------------------------------------------------------------------ Airflow
    def airflow(self):
        dag_paused = GaugeMetricFamily("airflow_dag_paused", "1, если DAG на паузе", labels=["dag_id"])
        last_state = GaugeMetricFamily("airflow_dag_last_run_state", "1 для состояния последнего запуска DAG",
                                       labels=["dag_id", "state"])
        last_start = GaugeMetricFamily("airflow_dag_last_run_start_timestamp_seconds", "Начало последнего запуска",
                                       labels=["dag_id"])
        last_dur = GaugeMetricFamily("airflow_dag_last_run_duration_seconds",
                                     "Длительность последнего запуска (для идущего - текущая)", labels=["dag_id"])
        last_ok = GaugeMetricFamily("airflow_dag_last_success_timestamp_seconds", "Окончание последнего успешного запуска",
                                    labels=["dag_id"])
        runs = GaugeMetricFamily("airflow_dag_runs", "Количество запусков DAG по состояниям", labels=["dag_id", "state"])
        t_state = GaugeMetricFamily("airflow_task_last_run_state", "1 для состояния задачи в последнем запуске DAG",
                                    labels=["dag_id", "task_id", "state"])
        t_dur = GaugeMetricFamily("airflow_task_last_run_duration_seconds", "Длительность задачи в последнем запуске",
                                  labels=["dag_id", "task_id"])
        t_try = GaugeMetricFamily("airflow_task_last_run_try_number", "Номер попытки задачи в последнем запуске",
                                  labels=["dag_id", "task_id"])
        import_err = GaugeMetricFamily("airflow_import_errors", "Ошибки импорта файлов DAG")
        now = datetime.now(timezone.utc)
        with closing(psycopg2.connect(AIRFLOW_DSN, connect_timeout=3)) as conn, conn.cursor() as cur:
            cur.execute("SELECT dag_id, is_paused FROM dag WHERE is_active")
            for dag_id, paused in cur.fetchall():
                dag_paused.add_metric([dag_id], 1.0 if paused else 0.0)
            cur.execute("SELECT DISTINCT ON (dag_id) dag_id, state, start_date, end_date, run_id FROM dag_run "
                        "ORDER BY dag_id, execution_date DESC")
            latest = cur.fetchall()
            for dag_id, state, start, end, _ in latest:
                for st in DAG_STATES:
                    last_state.add_metric([dag_id, st], 1.0 if state == st else 0.0)
                last_start.add_metric([dag_id], ts(start))
                if start:
                    last_dur.add_metric([dag_id], ((end or now) - start).total_seconds())
            cur.execute("SELECT dag_id, max(end_date) FROM dag_run WHERE state = 'success' GROUP BY dag_id")
            for dag_id, end in cur.fetchall():
                last_ok.add_metric([dag_id], ts(end))
            cur.execute("SELECT dag_id, state, count(*) FROM dag_run GROUP BY dag_id, state")
            for dag_id, state, n in cur.fetchall():
                runs.add_metric([dag_id, state or "none"], n)
            if latest:
                cur.execute("SELECT dag_id, task_id, coalesce(state, 'none'), coalesce(duration, 0), try_number "
                            "FROM task_instance WHERE (dag_id, run_id) IN %s", (tuple((d, r) for d, _, _, _, r in latest),))
                for dag_id, task_id, state, dur, tries in cur.fetchall():
                    for st in TASK_STATES:
                        t_state.add_metric([dag_id, task_id, st], 1.0 if state == st else 0.0)
                    t_dur.add_metric([dag_id, task_id], float(dur))
                    t_try.add_metric([dag_id, task_id], float(tries or 0))
            cur.execute("SELECT count(*) FROM import_error")
            import_err.add_metric([], cur.fetchone()[0])
        return [dag_paused, last_state, last_start, last_dur, last_ok, runs, t_state, t_dur, t_try, import_err]

    # --------------------------------------------------------------- ClickHouse
    def clickhouse(self):
        if self._ch is None:
            self._ch = clickhouse_connect.get_client(**CH, autogenerate_session_id=False, connect_timeout=3,
                                                     send_receive_timeout=15)
        ch = self._ch
        fresh = GaugeMetricFamily("sales_fact_last_ingested_timestamp_seconds", "Когда последний раз писали в fact_sales")
        last_event = GaugeMetricFamily("sales_fact_last_event_timestamp_seconds", "Максимальное время события в fact_sales")
        rows = GaugeMetricFamily("sales_fact_rows", "Строк в fact_sales (активные парты)")
        dim_rows = GaugeMetricFamily("sales_dim_rows", "Ключей в измерении (FINAL)", labels=["table"])
        r_ok = GaugeMetricFamily("clickhouse_mart_refresh_last_success_timestamp_seconds",
                                 "Последнее успешное обновление витрины", labels=["view"])
        r_next = GaugeMetricFamily("clickhouse_mart_refresh_next_timestamp_seconds", "Следующее обновление витрины",
                                   labels=["view"])
        r_err = GaugeMetricFamily("clickhouse_mart_refresh_failed", "1, если последнее обновление витрины завершилось ошибкой",
                                  labels=["view"])
        r_run = GaugeMetricFamily("clickhouse_mart_refresh_running", "1, если витрина обновляется сейчас", labels=["view"])
        mart_rows = GaugeMetricFamily("sales_mart_rows", "Строк в витрине", labels=["view"])

        row = ch.query("SELECT ifNull(toUnixTimestamp64Milli(max(ingested_at)) / 1000, 0), "
                       "ifNull(toUnixTimestamp64Milli(max(order_ts)) / 1000, 0) FROM fact_sales").result_rows[0]
        fresh.add_metric([], float(row[0]))
        last_event.add_metric([], float(row[1]))
        rows.add_metric([], float(ch.query("SELECT ifNull(sum(rows), 0) FROM system.parts "
                                           "WHERE database = 'sales' AND table = 'fact_sales' AND active").result_rows[0][0]))
        for table in DIM_TABLES:
            dim_rows.add_metric([table], float(ch.query(f"SELECT count() FROM (SELECT 1 FROM {table} FINAL)").result_rows[0][0]))
        for view, status, ok, nxt, has_err in ch.query(
                "SELECT view, status, ifNull(toUnixTimestamp(last_success_time), 0), "
                "ifNull(toUnixTimestamp(next_refresh_time), 0), exception != '' "
                "FROM system.view_refreshes WHERE database = 'sales'").result_rows:
            r_ok.add_metric([view], float(ok))
            r_next.add_metric([view], float(nxt))
            r_err.add_metric([view], 1.0 if has_err else 0.0)
            r_run.add_metric([view], 1.0 if status == "Running" else 0.0)
            mart_rows.add_metric([view], float(ch.query(f"SELECT count() FROM {view}").result_rows[0][0]))
        return [fresh, last_event, rows, dim_rows, r_ok, r_next, r_err, r_run, mart_rows]

    # ----------------------------------------------------------------- источники
    def sources(self):
        src = GaugeMetricFamily("sales_source_rows", "Записей в оперативном источнике", labels=["store", "entity"])
        with closing(psycopg2.connect(PG_DSN, connect_timeout=3)) as conn, conn.cursor() as cur:
            for entity in ("shops", "clients", "sellers"):
                cur.execute(f"SELECT count(*) FROM {entity}")
                src.add_metric(["postgres", entity], cur.fetchone()[0])
        mongo = MongoClient(MONGO_URI, serverSelectionTimeoutMS=3000)
        try:
            src.add_metric(["mongo", "products"], mongo[MONGO_DB]["products"].estimated_document_count())
        finally:
            mongo.close()
        return [src]

    # ------------------------------------------------------------------- collect
    def collect(self):
        up = GaugeMetricFamily("pipeline_exporter_section_up", "1, если секция метрик собрана успешно", labels=["section"])
        dur = GaugeMetricFamily("pipeline_exporter_section_duration_seconds", "Время сбора секции", labels=["section"])
        out = []
        for name, fn in (("airflow", self.airflow), ("clickhouse", self.clickhouse), ("sources", self.sources)):
            t0 = time.perf_counter()
            try:
                out += fn()
                up.add_metric([name], 1)
            except Exception:  # noqa: BLE001
                log.exception("section %s failed", name)
                up.add_metric([name], 0)
                if name == "clickhouse":
                    self._ch = None  # пересоздать соединение
            dur.add_metric([name], time.perf_counter() - t0)
        yield from out
        yield up
        yield dur


if __name__ == "__main__":
    REGISTRY.register(PipelineCollector())
    start_http_server(PORT)
    log.info("pipeline-exporter on :%s", PORT)
    while True:
        time.sleep(3600)
