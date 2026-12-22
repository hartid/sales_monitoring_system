"""streaming-service: Kafka (sales-events) -> дедупликация -> обогащение -> ClickHouse (fact_sales).

Гарантии:
  * at-least-once: оффсет коммитится только после успешной вставки в ClickHouse;
  * повторная доставка безвредна: ReplacingMergeTree схлопывает дубли, а витрины читаются с FINAL;
  * событие, для которого в dim_* ещё нет товара/магазина, не теряется и не пишется "наполовину":
    оно уходит в топик sales-events-retry и повторяется, пока справочники не приедут (Airflow),
    либо пока не истечёт RETRY_MAX_AGE_HOURS (тогда отбрасывается и логируется).
"""
from __future__ import annotations

import json
import logging
import signal
import threading
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import clickhouse_connect
from confluent_kafka import Consumer, KafkaError, Producer
from prometheus_client import start_http_server

from . import config as cfg
from . import metrics as m
from .transform import FACT_COLUMNS, Event, build_rows, parse_event

UTC = timezone.utc
log = logging.getLogger("streaming")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
stop = threading.Event()


class Pending:
    """Событие + метаданные попыток."""
    __slots__ = ("raw", "attempts", "first_seen", "retry_at", "kafka_ts")

    def __init__(self, raw: dict, attempts: int = 0, first_seen: datetime | None = None,
                 retry_at: datetime | None = None, kafka_ts: float | None = None):
        self.raw, self.attempts, self.first_seen = raw, attempts, first_seen or datetime.now(UTC)
        self.retry_at = retry_at
        self.kafka_ts = kafka_ts  # время публикации сообщения в Kafka, сек (epoch)


class DimLookup:
    """Читает из ClickHouse ставку комиссии магазина и себестоимость товара (с коротким кэшем)."""

    def __init__(self, ch):
        self.ch = ch
        self.rates: dict[int, tuple[Decimal, float]] = {}
        self.costs: dict[tuple[int, str], tuple[Decimal, float]] = {}

    def load(self, events: list[Event]) -> None:
        now = time.monotonic()
        shops = {e.shop_id for e in events if e.shop_id not in self.rates or self.rates[e.shop_id][1] < now}
        need = {(e.shop_id, i.product_id) for e in events for i in e.items
                if (e.shop_id, i.product_id) not in self.costs or self.costs[(e.shop_id, i.product_id)][1] < now}
        exp = now + cfg.DIM_CACHE_TTL_SEC
        if shops:
            res = self.ch.query(
                "SELECT shop_id, argMax(commission_rate, updated_at) FROM dim_shop "
                "WHERE shop_id IN {ids:Array(UInt32)} GROUP BY shop_id", parameters={"ids": sorted(shops)})
            for sid, rate in res.result_rows:
                self.rates[sid] = (Decimal(rate), exp)
        if need:
            res = self.ch.query(
                "SELECT shop_id, product_id, argMax(cost_price, updated_at) FROM dim_product "
                "WHERE shop_id IN {sids:Array(UInt32)} AND product_id IN {pids:Array(String)} "
                "GROUP BY shop_id, product_id",
                parameters={"sids": sorted({s for s, _ in need}), "pids": sorted({p for _, p in need})})
            for sid, pid, cost in res.result_rows:
                self.costs[(sid, pid)] = (Decimal(cost), exp)

    def rate(self, shop_id: int) -> Decimal | None:
        v = self.rates.get(shop_id)
        return v[0] if v else None

    def cost(self, shop_id: int, product_id: str) -> Decimal | None:
        v = self.costs.get((shop_id, product_id))
        return v[0] if v else None


class Worker(threading.Thread):
    """Один консьюмер: либо основной топик, либо retry-топик."""

    def __init__(self, topic: str, group: str, is_retry: bool):
        super().__init__(name=f"worker-{topic}", daemon=True)
        self.topic, self.group, self.is_retry = topic, group, is_retry
        self.ch = clickhouse_connect.get_client(
            host=cfg.CH_HOST, port=cfg.CH_PORT, username=cfg.CH_USER, password=cfg.CH_PASSWORD,
            database=cfg.CH_DB, autogenerate_session_id=False)
        self.dims = DimLookup(self.ch)
        self.producer = Producer({"bootstrap.servers": cfg.KAFKA_BOOTSTRAP, "enable.idempotence": True, "acks": "all"})
        self.consumer = Consumer({
            "bootstrap.servers": cfg.KAFKA_BOOTSTRAP, "group.id": group, "enable.auto.commit": False,
            "auto.offset.reset": "earliest", "max.poll.interval.ms": 600000,
        })
        self.log = logging.getLogger(f"streaming.{'retry' if is_retry else 'main'}")

    # ------------------------------------------------------------------ чтение
    def _read(self) -> tuple[list[Pending], int]:
        msgs = self.consumer.consume(num_messages=cfg.BATCH_SIZE, timeout=cfg.POLL_TIMEOUT_SEC)
        batch: list[Pending] = []
        for msg in msgs:
            if msg.error():
                if msg.error().code() != KafkaError._PARTITION_EOF:
                    m.PROCESSING_ERRORS.labels("kafka_consume").inc()
                    self.log.error("kafka error: %s", msg.error())
                continue
            m.CONSUMED.labels(self.topic).inc()
            try:
                body = json.loads(msg.value())
                if self.is_retry:
                    batch.append(Pending(body["event"], int(body["attempts"]),
                                         datetime.fromisoformat(body["first_seen"]),
                                         datetime.fromisoformat(body["retry_at"])))
                else:
                    ts_type, ts_ms = msg.timestamp()
                    batch.append(Pending(body, kafka_ts=ts_ms / 1000.0 if ts_ms and ts_ms > 0 else None))
            except (ValueError, KeyError, TypeError):
                m.DROPPED.labels("unparsable").inc()
                self.log.warning("dropping unparsable message at offset %s", msg.offset())
        return batch, len(msgs)

    # --------------------------------------------------------------- обработка
    def handle(self, batch: list[Pending]) -> None:
        parsed: list[tuple[Pending, Event]] = []
        seen: set = set()
        for p in batch:
            try:
                ev = parse_event(p.raw)
            except (ValueError, KeyError, TypeError) as e:
                m.EVENTS.labels("invalid").inc()
                m.DROPPED.labels("invalid").inc()
                self.log.warning("dropping invalid event: %s (%s)", e, str(p.raw)[:200])
                continue
            if ev.event_id in seen:  # дубль в рамках пачки
                m.EVENTS.labels("duplicate").inc()
                continue
            seen.add(ev.event_id)
            parsed.append((p, ev))
        if not parsed:
            return

        try:
            with m.DIM_LOOKUP_DURATION.time():
                self.dims.load([ev for _, ev in parsed])
        except Exception:
            m.PROCESSING_ERRORS.labels("dim_lookup").inc()
            raise
        now = datetime.now(UTC)
        rows: list[list] = []
        retry: list[Pending] = []
        for p, ev in parsed:
            rate = self.dims.rate(ev.shop_id)
            costs = [self.dims.cost(ev.shop_id, i.product_id) for i in ev.items]
            if rate is None or any(c is None for c in costs):
                retry.append(p)
                continue
            rows.extend(build_rows(ev, rate, costs, now))  # type: ignore[arg-type]

        if rows:
            try:
                with m.INSERT_DURATION.labels("fact_sales").time():
                    self.ch.insert("fact_sales", rows, column_names=FACT_COLUMNS)
            except Exception:
                m.INSERT_ERRORS.labels("fact_sales").inc()
                m.PROCESSING_ERRORS.labels("clickhouse_insert").inc()
                raise
            m.ROWS_INSERTED.inc(len(rows))
        done = time.time()
        deferred = {id(p) for p in retry}
        inserted = 0
        for p, _ in parsed:
            if id(p) in deferred:
                continue
            inserted += 1
            start = p.kafka_ts if not self.is_retry else p.first_seen.timestamp()
            if start:
                m.E2E_LATENCY.labels("retry" if self.is_retry else "main").observe(max(0.0, done - start))
        m.EVENTS.labels("inserted").inc(inserted)
        m.EVENTS.labels("deferred").inc(len(retry))
        try:
            for p in retry:
                self._schedule_retry(p)
            if retry:
                self.producer.flush(30)
        except Exception:
            m.PROCESSING_ERRORS.labels("kafka_retry_publish").inc()
            raise
        self.log.info("batch: in=%d inserted_rows=%d deferred=%d", len(batch), len(rows), len(retry))

    def _schedule_retry(self, p: Pending) -> None:
        age = datetime.now(UTC) - p.first_seen
        if age > timedelta(hours=cfg.RETRY_MAX_AGE_HOURS):
            m.DROPPED.labels("expired").inc()
            self.log.error("dropping event %s: no dimensions after %s", p.raw.get("event_id"), age)
            return
        envelope = {"event": p.raw, "attempts": p.attempts + 1, "first_seen": p.first_seen.isoformat(),
                    "retry_at": (datetime.now(UTC) + timedelta(seconds=cfg.RETRY_DELAY_SEC)).isoformat()}
        self.producer.produce(cfg.TOPIC_RETRY, key=str(p.raw.get("order_id", "")), value=json.dumps(envelope))
        self.producer.poll(0)

    def _wait_until_due(self, batch: list[Pending]) -> None:
        due = max(p.retry_at for p in batch if p.retry_at)
        while not stop.is_set() and datetime.now(UTC) < due:
            time.sleep(min(1.0, max(0.0, (due - datetime.now(UTC)).total_seconds())))

    def _probe_lag(self) -> None:
        """kafka_consumer_lag = конец партиции - закоммиченный оффсет группы."""
        try:
            parts = self.consumer.assignment()
            if not parts:
                return
            for tp in self.consumer.committed(parts, timeout=5):
                low, high = self.consumer.get_watermark_offsets(tp, timeout=5, cached=False)
                pos = tp.offset if tp.offset >= 0 else low
                m.LAG.labels(self.group, tp.topic, str(tp.partition)).set(max(0, high - pos))
        except Exception:  # noqa: BLE001
            m.PROCESSING_ERRORS.labels("lag_probe").inc()

    # -------------------------------------------------------------------- цикл
    def run(self) -> None:
        self.consumer.subscribe([self.topic])
        self.log.info("started, topic=%s group=%s", self.topic, self.group)
        wname = "retry" if self.is_retry else "main"
        last_probe = 0.0
        try:
            while not stop.is_set():
                if time.monotonic() - last_probe >= cfg.LAG_PROBE_INTERVAL_SEC:
                    self._probe_lag()
                    last_probe = time.monotonic()
                batch, polled = self._read()
                if polled == 0:
                    continue
                if batch:
                    if self.is_retry:
                        self._wait_until_due(batch)
                    delay = 1.0
                    while not stop.is_set():  # пока ClickHouse/Kafka недоступны - оффсет не коммитим
                        try:
                            with m.BATCH_DURATION.labels(wname).time():
                                self.handle(batch)
                            m.BATCH_SIZE.labels(wname).observe(len(batch))
                            m.LAST_BATCH.labels(wname).set_to_current_time()
                            break
                        except Exception:  # noqa: BLE001
                            m.PROCESSING_ERRORS.labels("batch").inc()
                            self.log.exception("batch failed, retrying in %.0fs", delay)
                            time.sleep(delay)
                            delay = min(delay * 2, 30.0)
                    if stop.is_set():
                        break
                self.consumer.commit(asynchronous=False)
        finally:
            self.consumer.close()
            self.ch.close()


def main() -> None:
    m.init_metrics()
    start_http_server(cfg.METRICS_PORT)
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    workers = [Worker(cfg.TOPIC_EVENTS, cfg.GROUP_ID, is_retry=False),
               Worker(cfg.TOPIC_RETRY, cfg.GROUP_ID + "-retry", is_retry=True)]
    for w in workers:
        w.start()
    while not stop.is_set() and all(w.is_alive() for w in workers):
        time.sleep(1)
    stop.set()
    for w in workers:
        w.join(timeout=15)


if __name__ == "__main__":
    main()
