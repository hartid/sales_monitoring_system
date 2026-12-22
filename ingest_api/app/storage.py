import json
import logging
from datetime import datetime, timezone

from confluent_kafka import Producer
from pymongo import UpdateOne
from pymongo.errors import BulkWriteError

log = logging.getLogger("ingest.storage")

# Обновляем только если updated_at новее (идемпотентность, ТЗ 2.1).
_UPSERT_SHOP = """
INSERT INTO shops (shop_id, name, commission_rate, currency, created_at, updated_at)
VALUES (%(shop_id)s, %(name)s, %(commission_rate)s, %(currency)s, COALESCE(%(created_at)s, now()), %(updated_at)s)
ON CONFLICT (shop_id) DO UPDATE SET name = EXCLUDED.name, commission_rate = EXCLUDED.commission_rate,
    currency = EXCLUDED.currency, updated_at = EXCLUDED.updated_at, ingested_at = now()
WHERE shops.updated_at < EXCLUDED.updated_at
"""
_UPSERT_CLIENT = """
INSERT INTO clients (shop_id, client_id, full_name, email, city, segment, updated_at)
VALUES (%(shop_id)s, %(client_id)s, %(full_name)s, %(email)s, %(city)s, %(segment)s, %(updated_at)s)
ON CONFLICT (shop_id, client_id) DO UPDATE SET full_name = EXCLUDED.full_name, email = EXCLUDED.email,
    city = EXCLUDED.city, segment = EXCLUDED.segment, updated_at = EXCLUDED.updated_at, ingested_at = now()
WHERE clients.updated_at < EXCLUDED.updated_at
"""
_UPSERT_SELLER = """
INSERT INTO sellers (shop_id, seller_id, full_name, region, hired_at, updated_at)
VALUES (%(shop_id)s, %(seller_id)s, %(full_name)s, %(region)s, %(hired_at)s, %(updated_at)s)
ON CONFLICT (shop_id, seller_id) DO UPDATE SET full_name = EXCLUDED.full_name, region = EXCLUDED.region,
    hired_at = EXCLUDED.hired_at, updated_at = EXCLUDED.updated_at, ingested_at = now()
WHERE sellers.updated_at < EXCLUDED.updated_at
"""
_SQL = {"shops": _UPSERT_SHOP, "clients": _UPSERT_CLIENT, "sellers": _UPSERT_SELLER}


def upsert_pg(pool, table: str, rows: list[dict]) -> None:
    with pool.connection() as conn:  # одна транзакция на пакет
        with conn.cursor() as cur:
            cur.executemany(_SQL[table], rows)


def upsert_products(collection, rows: list[dict]) -> None:
    now = datetime.now(timezone.utc)
    ops = []
    for r in rows:
        doc = {k: v for k, v in r.items() if k not in ("shop_id", "product_id")}
        doc["price"], doc["cost_price"] = float(r["price"]), float(r["cost_price"])
        doc["ingested_at"] = now
        ops.append(UpdateOne(
            {"shop_id": r["shop_id"], "product_id": r["product_id"], "updated_at": {"$lt": r["updated_at"]}},
            {"$set": doc}, upsert=True))
    try:
        collection.bulk_write(ops, ordered=False)
    except BulkWriteError as e:
        # 11000 = документ уже есть с более новым updated_at: пропускаем (идемпотентность)
        if any(err.get("code") != 11000 for err in e.details.get("writeErrors", [])):
            raise


class EventPublisher:
    def __init__(self, bootstrap: str, topic: str):
        self.topic = topic
        self.producer = Producer({
            "bootstrap.servers": bootstrap,
            "enable.idempotence": True,
            "acks": "all",
            "linger.ms": 20,
            "message.timeout.ms": 15000,
        })

    def publish(self, events: list[dict]) -> None:
        failures: list[str] = []

        def on_delivery(err, _msg):
            if err is not None:
                failures.append(str(err))

        for ev in events:
            while True:
                try:
                    self.producer.produce(self.topic, key=ev["order_id"], value=json.dumps(ev, ensure_ascii=False),
                                          on_delivery=on_delivery)
                    break
                except BufferError:
                    self.producer.poll(0.5)
        remaining = self.producer.flush(20)
        if failures or remaining:
            raise RuntimeError(f"kafka delivery failed: {failures[:1] or 'timeout'}")
