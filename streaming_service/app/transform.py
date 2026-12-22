"""Разбор канонического события и расчёт строк fact_sales (формулы из ТЗ, раздел 4)."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal

UTC = timezone.utc
CENT = Decimal("0.01")

# event_type -> (status, знак). created: сумма не признаётся (знак 0), но qty сохраняется.
EVENTS = {
    "order_created": ("created", 0),
    "order_paid": ("paid", 1),
    "order_cancelled": ("cancelled", -1),
    "order_returned": ("returned", -1),
}

FACT_COLUMNS = ["order_id", "line_no", "event_id", "shop_id", "order_ts", "client_id", "seller_id", "product_id",
                "qty", "price", "discount", "revenue", "cost", "commission", "profit", "status", "payment_type",
                "ingested_at"]


def q2(d: Decimal) -> Decimal:
    return d.quantize(CENT, rounding=ROUND_HALF_UP)


@dataclass
class Item:
    product_id: str
    qty: int
    price: Decimal
    discount: Decimal


@dataclass
class Event:
    event_id: uuid.UUID
    event_type: str
    order_id: str
    shop_id: int
    event_ts: datetime
    client_id: int
    seller_id: int
    items: list[Item]
    payment_type: str


def parse_event(d: dict) -> Event:
    """Строгая проверка канонического формата (ingest-api уже валидировал, это защита от мусора в топике)."""
    if d["event_type"] not in EVENTS:
        raise ValueError(f"unknown event_type {d['event_type']!r}")
    items = []
    for it in d["items"]:
        qty = int(it["qty"])
        price, discount = Decimal(str(it["price"])), Decimal(str(it["discount"]))
        if qty < 1 or price < 0 or not Decimal(0) <= discount <= Decimal(1):
            raise ValueError("invalid item")
        items.append(Item(str(it["product_id"]), qty, price, discount))
    if not items:
        raise ValueError("no items")
    ts = datetime.fromisoformat(str(d["event_ts"]).replace("Z", "+00:00"))
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=UTC)
    return Event(uuid.UUID(str(d["event_id"])), d["event_type"], str(d["order_id"]), int(d["shop_id"]),
                 ts.astimezone(UTC), int(d["client_id"]), int(d["seller_id"]), items, str(d["payment_type"]))


def build_rows(ev: Event, commission_rate: Decimal, cost_prices: list[Decimal], ingested_at: datetime) -> list[list]:
    status, sign = EVENTS[ev.event_type]
    rows = []
    for line_no, (it, cost_price) in enumerate(zip(ev.items, cost_prices), start=1):
        revenue = q2(it.qty * it.price * (1 - it.discount))
        cost = q2(it.qty * cost_price)
        commission = q2(revenue * commission_rate)
        profit = revenue - cost - commission
        qty = it.qty if sign >= 0 else -it.qty
        k = Decimal(sign)  # 0 для created, ±1 для остальных
        rows.append([
            ev.order_id, line_no, ev.event_id, ev.shop_id, ev.event_ts, ev.client_id, ev.seller_id, it.product_id,
            qty, it.price, it.discount, revenue * k, cost * k, commission * k, profit * k,
            status, ev.payment_type, ingested_at,
        ])
    return rows
