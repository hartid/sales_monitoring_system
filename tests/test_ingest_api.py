"""HTTP-слой ingest-api на заглушках PostgreSQL/MongoDB/Kafka (без Docker)."""
import hashlib
import os
import sys
from contextlib import contextmanager
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "ingest_api"), os.path.join(ROOT, "shop_emulator")]

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import routers  # noqa: E402
from emulator.dialects import DIALECTS  # noqa: E402
from emulator.world import ShopWorld  # noqa: E402

TOKENS = {hashlib.sha256(b"shop-1-token").hexdigest(): (1, ["ingest:master", "ingest:orders"]),
          hashlib.sha256(b"shop-2-token").hexdigest(): (2, ["ingest:master", "ingest:orders"]),
          hashlib.sha256(b"orders-only").hexdigest(): (1, ["ingest:orders"])}


class FakeCursor:
    def __init__(self, store): self.store = store
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def executemany(self, sql, rows): self.store.append((sql.split()[2], list(rows)))


class FakeConn:
    def __init__(self, store): self.store, self.row = store, None
    def execute(self, sql, params):
        self.row = TOKENS.get(params[0]); return self
    def fetchone(self): return self.row
    def cursor(self): return FakeCursor(self.store)


class FakePool:
    def __init__(self): self.store = []
    @contextmanager
    def connection(self): yield FakeConn(self.store)


class FakeMongo:
    def __init__(self): self.ops = []
    def bulk_write(self, ops, ordered=False): self.ops += ops


class FakePublisher:
    topic = "sales-events"
    def __init__(self): self.events = []
    def publish(self, events): self.events += events


@pytest.fixture()
def env():
    app = FastAPI()
    app.include_router(routers.router)
    app.state.pg, app.state.mongo_products, app.state.publisher = FakePool(), FakeMongo(), FakePublisher()
    return TestClient(app), app


def hdr(shop_id, token=None):
    return DIALECTS[(shop_id - 1) % 3].headers(token or f"shop-{shop_id}-token")


def test_auth_required(env):
    c, _ = env
    assert c.post("/api/v1/ingest/clients", json=[]).status_code == 401
    assert c.post("/api/v1/ingest/clients", json=[], headers={"Authorization": "Bearer nope"}).status_code == 401


def test_scope_enforced(env):
    c, _ = env
    r = c.post("/api/v1/ingest/clients", json=[{"id": 1, "fio": "A B"}], headers={"Authorization": "Bearer orders-only"})
    assert r.status_code == 403


@pytest.mark.parametrize("shop_id", [1, 2])
def test_master_and_orders_flow(env, shop_id):
    c, app = env
    d, world = DIALECTS[(shop_id - 1) % 3], ShopWorld(shop_id)
    data = world.initial_load()
    for kind in ("shops", "sellers", "clients", "products"):
        recs = [getattr(d, kind[:-1])(r) for r in data[kind]]
        r = c.post(f"/api/v1/ingest/{kind}", json=d.wrap(kind, shop_id, recs), headers=hdr(shop_id))
        assert r.status_code == 200 and r.json()["accepted"] == len(recs), r.text
    assert {t for t, _ in app.state.pg.store} == {"shops", "sellers", "clients"}
    assert len(app.state.mongo_products.ops) == len(data["products"])
    events = []
    for _ in range(5):
        events += world.tick(datetime.now(timezone.utc), 60)
    r = c.post("/api/v1/ingest/orders", json=d.wrap("orders", shop_id, [d.order_event(e) for e in events]), headers=hdr(shop_id))
    assert r.status_code == 202 and r.json()["accepted"] == len(events)
    assert len(app.state.publisher.events) == len(events)


def test_foreign_shop_is_403_and_nothing_written(env):
    c, app = env
    r = c.post("/api/v1/ingest/clients", headers=hdr(1),
               json={"shop_id": 2, "items": [{"client_id": 1, "full_name": "Иванов Иван"}]})
    assert r.status_code == 403 and not app.state.pg.store


def test_partially_invalid_batch(env):
    c, app = env
    good = {"order_id": "A", "event_type": "order_paid", "event_ts": "2026-10-06T10:15:00Z", "client_id": 1, "seller_id": 2,
            "items": [{"product_id": "p-1", "qty": 1, "price": 10, "discount": 0}], "payment_type": "card", "total_amount": 10}
    bad = {**good, "order_id": "B", "total_amount": 999}
    r = c.post("/api/v1/ingest/orders", json={"shop_id": 1, "events": [good, bad]}, headers=hdr(1))
    assert r.status_code == 202 and r.json()["accepted"] == 1 and r.json()["rejected"] == 1
    assert [e["order_id"] for e in app.state.publisher.events] == ["A"]
    r = c.post("/api/v1/ingest/orders", json={"shop_id": 1, "events": [bad]}, headers=hdr(1))
    assert r.status_code == 422
