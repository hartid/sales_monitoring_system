"""Три «диалекта» внешних магазинов: каждый присылает данные в своём формате.

0 - канонический (как в ТЗ), Bearer-токен;
1 - camelCase, вложенные объекты, epoch-время, суммы строками, токен в X-API-Key;
2 - «русский» плоский формат: обёртки {"order": {...}}, даты ДД.ММ.ГГГГ, запятая в суммах, % скидки.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

UTC = timezone.utc


def iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def ru_dt(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%d.%m.%Y %H:%M:%S")


def ru_num(x: float) -> str:
    return f"{x:,.2f}".replace(",", " ").replace(".", ",")


def epoch_ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


# --------------------------------------------------------------------- dialect 0
class Canonical:
    name = "canonical"

    def headers(self, token: str) -> dict:
        return {"Authorization": f"Bearer {token}"}

    def wrap(self, kind: str, shop_id: int, records: list) -> object:
        key = "events" if kind == "orders" else "items"
        return {"shop_id": shop_id, key: records}

    def shop(self, r):
        return {"shop_id": r["shop_id"], "name": r["name"], "commission_rate": r["commission_rate"],
                "currency": r["currency"], "created_at": iso(r["created_at"]), "updated_at": iso(r["updated_at"])}

    def client(self, r):
        return {**r, "updated_at": iso(r["updated_at"])}

    def seller(self, r):
        return {**r, "hired_at": r["hired_at"].isoformat(), "updated_at": iso(r["updated_at"])}

    def product(self, r):
        return {"product_id": r["product_id"], "name": r["name"], "category": r["category"],
                "subcategory": r["subcategory"], "price": r["price"], "cost_price": r["cost_price"],
                "currency": r["currency"], "attributes": {"brand": r["brand"], "unit": r["unit"]},
                "updated_at": iso(r["updated_at"])}

    def order_event(self, e):
        return {**e, "event_ts": iso(e["event_ts"])}


# --------------------------------------------------------------------- dialect 1
class CamelCase:
    name = "camelCase"
    TYPES = {"order_created": "CREATED", "order_paid": "PAID", "order_cancelled": "CANCELLED",
             "order_returned": "RETURNED"}

    def headers(self, token: str) -> dict:
        return {"X-API-Key": token}

    def wrap(self, kind: str, shop_id: int, records: list) -> object:
        return {"shopId": shop_id, "events" if kind == "orders" else "data": records}

    def shop(self, r):
        return {"shopId": r["shop_id"], "shopName": r["name"], "commission": f"{r['commission_rate'] * 100:.1f}%",
                "currencyCode": r["currency"], "modifiedAt": int(r["updated_at"].timestamp())}

    def client(self, r):
        return {"clientId": r["client_id"], "fullName": r["full_name"], "email": r["email"].upper(),
                "city": r["city"], "clientSegment": r["segment"], "updatedAt": epoch_ms(r["updated_at"])}

    def seller(self, r):
        return {"sellerId": r["seller_id"], "fullName": r["full_name"], "region": r["region"],
                "hiredAt": r["hired_at"].isoformat(), "updatedAt": epoch_ms(r["updated_at"])}

    def product(self, r):
        return {"sku": r["product_id"], "title": r["name"], "categoryPath": f"{r['category']} > {r['subcategory']}",
                "price": f"{r['price']:.2f}", "purchasePrice": f"{r['cost_price']:.2f}", "brand": r["brand"],
                "unit": r["unit"], "currencyCode": r["currency"], "updatedAt": epoch_ms(r["updated_at"])}

    def order_event(self, e):
        return {
            "id": e["order_id"], "eventId": e["event_id"], "type": self.TYPES.get(e["event_type"], e["event_type"]),
            "ts": epoch_ms(e["event_ts"]), "customer": {"id": e["client_id"]}, "manager": {"id": e["seller_id"]},
            "lines": [{"sku": i["product_id"], "quantity": i["qty"], "unitPrice": f"{i['price']:.2f}",
                       "discountPercent": round(i["discount"] * 100, 2)} for i in e["items"]],
            "payment": {"type": e["payment_type"].upper(), "amount": f"{e['total_amount']:.2f}"},
        }


# --------------------------------------------------------------------- dialect 2
class RussianFlat:
    name = "russian-flat"
    TYPES = {"order_created": "создан", "order_paid": "оплачен", "order_cancelled": "отменён",
             "order_returned": "возврат"}
    PAY = {"card": "Карта", "cash": "Наличные", "online": "Онлайн", "sbp": "СБП", "credit": "Рассрочка"}

    def headers(self, token: str) -> dict:
        return {"Authorization": f"Bearer {token}"}

    def wrap(self, kind: str, shop_id: int, records: list) -> object:
        return records  # голый массив: shop_id берётся из токена

    def shop(self, r):
        return {"magazin": {"caption": r["name"], "fee_pct": f"{r['commission_rate'] * 100:.1f}%", "curr": r["currency"],
                            "modified": ru_dt(r["updated_at"])}}

    def client(self, r):
        return {"client": {"id": r["client_id"], "fio": r["full_name"], "mail": r["email"], "city": r["city"],
                           "tier": r["segment"], "modified": ru_dt(r["updated_at"])}}

    def seller(self, r):
        return {"employee": {"id": r["seller_id"], "fio": r["full_name"], "area": r["region"],
                             "hire_date": r["hired_at"].strftime("%d.%m.%Y"), "modified": ru_dt(r["updated_at"])}}

    def product(self, r):
        return {"item": {"article": r["product_id"], "caption": r["name"],
                         "group": f"{r['category']} / {r['subcategory']}", "retail_price": ru_num(r["price"]),
                         "buy_price": ru_num(r["cost_price"]), "vendor": r["brand"], "measure": r["unit"],
                         "modified": ru_dt(r["updated_at"])}}

    def order_event(self, e):
        return {"order": {
            "number": e["order_id"], "message_guid": e["event_id"],
            "status": self.TYPES.get(e["event_type"], e["event_type"]), "datetime": ru_dt(e["event_ts"]),
            "buyer_id": e["client_id"], "employee_id": e["seller_id"],
            "pay_method": self.PAY.get(e["payment_type"], e["payment_type"]), "sum": ru_num(e["total_amount"]),
            "positions": [{"article": i["product_id"], "count": i["qty"], "unit_price": ru_num(i["price"]),
                           "sale_pct": f"{round(i['discount'] * 100)}%"} for i in e["items"]],
        }}


DIALECTS = [Canonical(), CamelCase(), RussianFlat()]


def dialect_for(shop_id: int):
    return DIALECTS[(shop_id - 1) % len(DIALECTS)]
