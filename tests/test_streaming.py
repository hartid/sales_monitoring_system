"""Логика streaming-service на заглушках ClickHouse и Kafka (без Docker)."""
import importlib.util
import json
import os
import sys
import uuid
from decimal import Decimal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_pkg = os.path.join(ROOT, "streaming_service", "app")
_spec = importlib.util.spec_from_file_location("streaming_app", os.path.join(_pkg, "__init__.py"),
                                               submodule_search_locations=[_pkg])
_mod = importlib.util.module_from_spec(_spec)
sys.modules["streaming_app"] = _mod
_spec.loader.exec_module(_mod)

import logging  # noqa: E402

from streaming_app import main as sm  # noqa: E402
from streaming_app import metrics as m  # noqa: E402


class Res:
    def __init__(self, rows): self.result_rows = rows


class FakeCH:
    def __init__(self, shops, products, fail=False):
        self.shops, self.products, self.fail, self.inserted = shops, products, fail, []

    def query(self, sql, parameters=None):
        if "dim_shop" in sql:
            return Res([(s, r) for s, r in self.shops.items() if s in parameters["ids"]])
        return Res([(s, p, c) for (s, p), c in self.products.items()])

    def insert(self, table, rows, column_names=None):
        if self.fail:
            raise RuntimeError("clickhouse down")
        self.inserted += rows


class FakeProducer:
    def __init__(self): self.sent = []
    def produce(self, topic, key=None, value=None): self.sent.append((topic, key, json.loads(value)))
    def poll(self, t): pass
    def flush(self, t): pass


def worker(ch, is_retry=False):
    w = sm.Worker.__new__(sm.Worker)
    w.ch, w.dims, w.producer = ch, sm.DimLookup(ch), FakeProducer()
    w.is_retry, w.topic, w.group, w.log = is_retry, "t", "g", logging.getLogger("t")
    return w


def ev(order="o1", etype="order_paid", qty=2, pid="p-1", eid=None):
    return {"event_id": eid or str(uuid.uuid4()), "event_type": etype, "order_id": order, "shop_id": 1,
            "event_ts": "2026-12-20T10:00:00.000Z", "client_id": 5, "seller_id": 7, "payment_type": "card",
            "items": [{"product_id": pid, "qty": qty, "price": 599.0, "discount": 0.1}], "total_amount": 1078.2}


def val(metric, **labels):
    return metric.labels(**labels)._value.get() if labels else metric._value.get()


def test_enrich_dedupe_and_insert():
    ch = FakeCH({1: Decimal("0.1")}, {(1, "p-1"): Decimal("300")})
    w = worker(ch)
    e = ev()
    before = val(m.EVENTS, result="inserted")
    w.handle([sm.Pending(e), sm.Pending(dict(e)), sm.Pending(ev("o2", "order_returned"))])
    assert len(ch.inserted) == 2  # дубль event_id отброшен
    paid = next(r for r in ch.inserted if r[15] == "paid")
    assert (paid[11], paid[12], paid[13], paid[14]) == (Decimal("1078.20"), Decimal("600.00"), Decimal("107.82"), Decimal("370.38"))
    ret = next(r for r in ch.inserted if r[15] == "returned")
    assert ret[8] == -2 and ret[11] == Decimal("-1078.20")
    assert val(m.EVENTS, result="inserted") - before == 2


def test_missing_dimensions_go_to_retry_topic_not_clickhouse():
    ch = FakeCH({1: Decimal("0.1")}, {})
    w = worker(ch)
    before = val(m.EVENTS, result="deferred")
    w.handle([sm.Pending(ev())])
    assert ch.inserted == []
    topic, key, env = w.producer.sent[0]
    assert topic == "sales-events-retry" and key == "o1" and env["attempts"] == 1 and env["event"]["order_id"] == "o1"
    assert val(m.EVENTS, result="deferred") - before == 1


def test_invalid_event_is_dropped():
    ch = FakeCH({1: Decimal("0.1")}, {(1, "p-1"): Decimal("300")})
    w = worker(ch)
    bad = ev(qty=-1)
    before = val(m.DROPPED, reason="invalid")
    w.handle([sm.Pending(bad)])
    assert ch.inserted == [] and w.producer.sent == []
    assert val(m.DROPPED, reason="invalid") - before == 1


def test_clickhouse_failure_raises_and_counts():
    ch = FakeCH({1: Decimal("0.1")}, {(1, "p-1"): Decimal("300")}, fail=True)
    w = worker(ch)
    before = val(m.INSERT_ERRORS, table="fact_sales")
    try:
        w.handle([sm.Pending(ev())])
        raise AssertionError("must raise so that the offset is not committed")
    except RuntimeError:
        pass
    assert val(m.INSERT_ERRORS, table="fact_sales") - before == 1
