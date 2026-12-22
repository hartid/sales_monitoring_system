"""Эмулятор -> нормализатор ingest-api: все диалекты должны приводиться к каноническому виду.

Запуск: python -m pytest tests -q   (из корня проекта; нужен только pytest)
"""
import os
import sys
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "ingest_api"), os.path.join(ROOT, "shop_emulator")]

import pytest  # noqa: E402

from app import normalize as nz  # noqa: E402
from emulator import config as cfg  # noqa: E402
from emulator.dialects import DIALECTS  # noqa: E402
from emulator.world import ShopWorld  # noqa: E402

NORMALIZERS = {"shops": nz.normalize_shop, "clients": nz.normalize_client,
               "sellers": nz.normalize_seller, "products": nz.normalize_product}


def _run(body, shop_id, normalizer):
    claimed, records = nz.unwrap(body)
    nz.check_shop(claimed, shop_id)
    return [normalizer(r, shop_id) for r in records]


@pytest.mark.parametrize("shop_id", [1, 2, 3])
def test_master_data_all_dialects(shop_id):
    world, d = ShopWorld(shop_id), DIALECTS[(shop_id - 1) % 3]
    data = world.initial_load()
    for kind, norm in NORMALIZERS.items():
        render = getattr(d, kind[:-1])
        out = _run(d.wrap(kind, shop_id, [render(r) for r in data[kind]]), shop_id, norm)
        assert len(out) == len(data[kind]), (d.name, kind)
    src = data["products"][0]
    got = _run(d.wrap("products", shop_id, [d.product(src)]), shop_id, nz.normalize_product)[0]
    assert got["product_id"] == src["product_id"] and float(got["price"]) == src["price"]
    assert got["attributes"]["brand"] == src["brand"] and got["category"] == src["category"]
    assert got["subcategory"] == src["subcategory"] and float(got["cost_price"]) == src["cost_price"]
    c = data["clients"][0]
    gc = _run(d.wrap("clients", shop_id, [d.client(c)]), shop_id, nz.normalize_client)[0]
    assert gc["email"] == c["email"] and gc["segment"] == c["segment"] and gc["client_id"] == c["client_id"]
    sh = _run(d.wrap("shops", shop_id, [d.shop(data["shops"][0])]), shop_id, nz.normalize_shop)[0]
    assert abs(float(sh["commission_rate"]) - data["shops"][0]["commission_rate"]) < 0.0006


@pytest.mark.parametrize("shop_id", [1, 2, 3])
def test_orders_all_dialects_equal_canonical(shop_id):
    world, d = ShopWorld(shop_id), DIALECTS[(shop_id - 1) % 3]
    events = []
    for _ in range(6):
        events += world.tick(datetime.now(timezone.utc), 60)
    assert events
    out = _run(d.wrap("orders", shop_id, [d.order_event(e) for e in events]), shop_id, nz.normalize_order_event)
    for src, got in zip(events, out):
        assert got["event_id"] == src["event_id"] and got["event_type"] == src["event_type"]
        assert got["order_id"] == src["order_id"] and got["shop_id"] == shop_id
        assert got["client_id"] == src["client_id"] and got["seller_id"] == src["seller_id"]
        assert got["payment_type"] == src["payment_type"]
        assert abs(got["total_amount"] - src["total_amount"]) < 0.011
        assert [(i["product_id"], i["qty"]) for i in got["items"]] == [(i["product_id"], i["qty"]) for i in src["items"]]
        for a, b in zip(got["items"], src["items"]):
            assert abs(a["price"] - b["price"]) < 0.006 and abs(a["discount"] - b["discount"]) < 0.006


def test_invalid_events_are_rejected():
    original_invalid_rate = cfg.INVALID_RATE
    original_duplicate_rate = cfg.DUPLICATE_RATE
    original_late_rate = cfg.LATE_RATE
    original_orders_per_minute = cfg.ORDERS_PER_MINUTE
    try:
        cfg.INVALID_RATE = 1.0
        cfg.DUPLICATE_RATE = 0.0
        cfg.LATE_RATE = 0.0
        cfg.ORDERS_PER_MINUTE = 10

        for shop_id in (1, 2, 3):
            world, d = ShopWorld(shop_id), DIALECTS[(shop_id - 1) % 3]
            raw_events = world.tick(datetime.now(timezone.utc), 60) + world.tick(datetime.now(timezone.utc), 60)
            events = world.add_noise(raw_events)
            assert events, f"Список событий пуст для shop_id={shop_id}, несмотря на высокий ORDERS_PER_MINUTE"
            for e in events:
                with pytest.raises(nz.RecordError):
                    nz.normalize_order_event(d.order_event(e), shop_id)

    finally:
        cfg.INVALID_RATE = original_invalid_rate
        cfg.DUPLICATE_RATE = original_duplicate_rate
        cfg.LATE_RATE = original_late_rate
        cfg.ORDERS_PER_MINUTE = original_orders_per_minute


def test_foreign_shop_id_is_forbidden():
    with pytest.raises(nz.ShopMismatch):
        claimed, _ = nz.unwrap({"shop_id": 2, "items": [{"client_id": 1, "full_name": "A"}]})
        nz.check_shop(claimed, 1)
    with pytest.raises(nz.ShopMismatch):
        claimed, _ = nz.unwrap({"shop_id": 1, "items": [{"shop_id": 5, "client_id": 1, "full_name": "A"}]})
        nz.check_shop(claimed, 1)


def test_missing_event_id_is_deterministic():
    ev = {"order_id": "A1", "type": "paid", "ts": "2026-10-06T10:15:00Z", "client_id": 1, "seller_id": 2,
          "items": [{"sku": "p-1", "qty": 2, "price": 599, "discount": 0.1}], "payment": "card"}
    a, b = nz.normalize_order_event(ev, 1), nz.normalize_order_event(dict(ev), 1)
    assert a["event_id"] == b["event_id"] and a["total_amount"] == 1078.2


def test_backfill_is_deterministic_and_idempotent():
    """Один и тот же слот даёт те же event_id/order_id/время - повторный запуск не удвоит историю."""
    import random

    def run(shop_id):
        w, out = ShopWorld(shop_id), []
        for slot in range(2_000_000, 2_000_030):
            rnd = random.Random(f"{shop_id}:{slot}")
            at = datetime.fromtimestamp((slot + 1) * 900, tz=timezone.utc)
            out += w.add_noise(w.tick(at, 900, rnd=rnd, slot=slot), rnd=rnd)
        return out

    a, b = run(1), run(1)
    assert a and [(e["event_id"], e["order_id"], e["event_ts"], e["event_type"]) for e in a] == \
        [(e["event_id"], e["order_id"], e["event_ts"], e["event_type"]) for e in b]
    types = {e["event_type"] for e in a}
    assert {"order_created", "order_paid"} <= types
