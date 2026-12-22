"""Приведение «разных видов» входящих данных к единой модели.

Магазины присылают данные в своих форматах: другие имена полей (snake/camel/kebab,
русские и английские синонимы), вложенные объекты, обёртки вида {"order": {...}},
даты ISO / epoch / «ДД.ММ.ГГГГ», суммы строками с запятой и т.д.
Здесь всё это сводится к каноническому виду из ТЗ (разделы 2.1-2.4).
"""
from __future__ import annotations

import re
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Iterable

UTC = timezone.utc
CENT = Decimal("0.01")
_NS = uuid.UUID("6f1c2f0e-7a53-4c0a-9a55-0d6f3c1b7e11")


class RecordError(ValueError):
    """Запись не прошла нормализацию/валидацию (в хранилища не попадает)."""


class ShopMismatch(ValueError):
    """shop_id в теле запроса не совпадает с shop_id токена (HTTP 403)."""


# --------------------------------------------------------------------------- keys
_KEY_RE = re.compile(r"[\s_\-.]+")


def nkey(k: Any) -> str:
    return _KEY_RE.sub("", str(k).lower())


def flatten(rec: dict) -> dict:
    """Плоский словарь с нормализованными ключами; вложенные ключи получают префикс родителя
    (customer.id -> customerid). Списки сохраняются как есть."""
    out: dict[str, Any] = {}

    def walk(d: dict, prefix: str) -> None:
        for k, v in d.items():
            nk = prefix + nkey(k)
            out.setdefault(nk, v)
            if isinstance(v, dict):
                walk(v, nk)

    walk(rec, "")
    return out


def pick(flat: dict, *aliases: str) -> Any:
    """Первое непустое скалярное значение по списку алиасов."""
    for a in aliases:
        v = flat.get(a)
        if v is None or isinstance(v, (dict, list)):
            continue
        if isinstance(v, str) and not v.strip():
            continue
        return v
    return None


def pick_key(flat: dict, *aliases: str) -> str | None:
    for a in aliases:
        v = flat.get(a)
        if v is not None and not isinstance(v, (dict, list)) and v != "":
            return a
    return None


# ------------------------------------------------------------------------- coercion
def to_str(v: Any, field: str, required: bool = True, max_len: int = 255) -> str | None:
    if v is None or (isinstance(v, str) and not v.strip()):
        if required:
            raise RecordError(f"missing {field}")
        return None
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = str(v).strip()
    if len(s) > max_len:
        raise RecordError(f"{field} too long")
    return s


def to_int(v: Any, field: str) -> int:
    if v is None or isinstance(v, bool):
        raise RecordError(f"missing or invalid {field}")
    try:
        if isinstance(v, float):
            if not v.is_integer():
                raise ValueError
            return int(v)
        return int(str(v).strip())
    except ValueError:
        raise RecordError(f"{field} must be an integer: {v!r}") from None


def to_decimal(v: Any, field: str) -> Decimal:
    if v is None or isinstance(v, bool):
        raise RecordError(f"missing or invalid {field}")
    try:
        if isinstance(v, (int, float)):
            return Decimal(str(v))
        s = re.sub(r"[^\d.,\-+]", "", str(v).replace(",", "."))
        if s.count(".") > 1:  # «1.299.00»: последняя точка - десятичная
            head, _, tail = s.rpartition(".")
            s = head.replace(".", "") + "." + tail
        return Decimal(s)
    except (InvalidOperation, ValueError):
        raise RecordError(f"{field} must be a number: {v!r}") from None


def to_rate(v: Any, field: str, percent_hint: bool = False) -> Decimal:
    """Доля 0..1. «10%», 10 (проценты) и 0.1 приводятся к 0.1."""
    d = to_decimal(v, field)
    if (isinstance(v, str) and v.strip().endswith("%")) or percent_hint or d > 1:
        d = d / 100
    if not Decimal(0) <= d <= Decimal(1):
        raise RecordError(f"{field} out of range: {v!r}")
    return d


_DT_FORMATS = (
    "%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M", "%d.%m.%Y",
    "%d/%m/%Y %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S",
)


def to_dt(v: Any, field: str) -> datetime:
    if v is None or isinstance(v, bool):
        raise RecordError(f"missing {field}")
    try:
        if isinstance(v, (int, float)) or (isinstance(v, str) and re.fullmatch(r"\d{9,13}(\.\d+)?", v.strip())):
            x = float(v)
            if x > 1e11:  # миллисекунды
                x /= 1000.0
            return datetime.fromtimestamp(x, tz=UTC)
        s = str(v).strip()
        try:
            dt = datetime.fromisoformat(s)
        except ValueError:
            for fmt in _DT_FORMATS:
                try:
                    dt = datetime.strptime(s, fmt)
                    break
                except ValueError:
                    continue
            else:
                raise RecordError(f"{field} is not a valid datetime: {v!r}")
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)
    except (OverflowError, OSError, ValueError):
        raise RecordError(f"{field} is not a valid datetime: {v!r}") from None


def iso_z(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def q2(d: Decimal) -> Decimal:
    return d.quantize(CENT, rounding=ROUND_HALF_UP)


# ----------------------------------------------------------------------- dictionaries
def _norm_word(v: Any) -> str:
    return nkey(v).replace("ё", "е")


_EVENT_TYPES = {
    "order_created": ("ordercreated", "created", "create", "new", "placed", "создан", "создано", "новый", "оформлен"),
    "order_paid": ("orderpaid", "paid", "payment", "payed", "оплачен", "оплачено", "оплата"),
    "order_cancelled": ("ordercancelled", "ordercanceled", "cancelled", "canceled", "cancel", "отменен", "отменено", "отмена"),
    "order_returned": ("orderreturned", "returned", "return", "refund", "refunded", "возврат", "возвращен"),
}
_EVENT_LOOKUP = {w: k for k, ws in _EVENT_TYPES.items() for w in ws}

_PAYMENTS = {
    "card": ("card", "creditcard", "debitcard", "bankcard", "карта", "картой", "банковскаякарта"),
    "cash": ("cash", "наличные", "наличными", "наличка"),
    "online": ("online", "onlinepayment", "internet", "онлайн", "электронно"),
    "sbp": ("sbp", "fps", "сбп"),
    "credit": ("credit", "installment", "кредит", "рассрочка"),
}
_PAYMENT_LOOKUP = {w: k for k, ws in _PAYMENTS.items() for w in ws}


def map_event_type(v: Any) -> str:
    key = _norm_word(v) if v is not None else ""
    if key not in _EVENT_LOOKUP:
        raise RecordError(f"unknown event_type: {v!r}")
    return _EVENT_LOOKUP[key]


def map_payment(v: Any) -> str:
    if v is None:
        raise RecordError("missing payment_type")
    return _PAYMENT_LOOKUP.get(_norm_word(v), "other")


# ------------------------------------------------------------------------- unwrapping
_LIST_KEYS = ("items", "data", "records", "rows", "payload", "clients", "customers", "sellers",
              "managers", "employees", "products", "goods", "catalog", "shops", "stores",
              "orders", "events", "messages")
_SHOP_KEYS = ("shopid", "storeid", "shop", "store", "merchantid")


def _unwrap_record(rec: Any) -> Any:
    """{"order": {...}} -> {...}"""
    if isinstance(rec, dict) and len(rec) == 1:
        only = next(iter(rec.values()))
        if isinstance(only, dict):
            return only
    return rec


def unwrap(body: Any) -> tuple[list[Any], list[Any]]:
    """Возвращает (заявленные shop_id, список записей) для любой из форм тела запроса."""
    claimed: list[Any] = []
    if isinstance(body, list):
        records = body
    elif isinstance(body, dict):
        flat = {nkey(k): v for k, v in body.items()}
        sid = pick(flat, *_SHOP_KEYS)
        if sid is not None:
            claimed.append(sid)
        records = None
        for k in _LIST_KEYS:
            if isinstance(flat.get(k), list):
                records = flat[k]
                break
        if records is None:
            records = [body]
    else:
        raise RecordError("body must be an object or an array")
    records = [_unwrap_record(r) for r in records]
    for r in records:
        if isinstance(r, dict):
            sid = pick(flatten(r), *_SHOP_KEYS)
            if sid is not None:
                claimed.append(sid)
    return claimed, records


def check_shop(claimed: Iterable[Any], shop_id: int) -> None:
    for c in claimed:
        try:
            ok = to_int(c, "shop_id") == shop_id
        except RecordError:
            ok = False
        if not ok:
            raise ShopMismatch(f"shop_id {c!r} does not match token shop_id {shop_id}")


# --------------------------------------------------------------------------- masters
def _updated_at(flat: dict) -> datetime:
    v = pick(flat, "updatedat", "modifiedat", "lastmodified", "modified", "updated", "changedat", "ts")
    return to_dt(v, "updated_at") if v is not None else datetime.now(UTC)


def normalize_shop(rec: dict, shop_id: int) -> dict:
    f = flatten(rec)
    name = to_str(pick(f, "name", "shopname", "storename", "title", "caption"), "name")
    key = pick_key(f, "commissionrate", "commission", "fee", "feerate", "commissionpct", "feepct", "commissionpercent")
    if key is None:
        raise RecordError("missing commission_rate")
    rate = to_rate(f[key], "commission_rate", percent_hint=key.endswith(("pct", "percent")))
    currency = (to_str(pick(f, "currency", "currencycode", "curr"), "currency", required=False, max_len=3) or "RUB").upper()
    created = pick(f, "createdat", "created", "registeredat")
    return {
        "shop_id": shop_id, "name": name, "commission_rate": rate, "currency": currency,
        "created_at": to_dt(created, "created_at") if created is not None else None,
        "updated_at": _updated_at(f),
    }


def _full_name(f: dict) -> str:
    name = pick(f, "fullname", "name", "clientname", "customername", "sellername", "fio", "employeename")
    if name is None:
        first = pick(f, "firstname", "givenname")
        last = pick(f, "lastname", "surname", "familyname")
        name = " ".join(str(x) for x in (last, first) if x)
    return to_str(name, "full_name")


def normalize_client(rec: dict, shop_id: int) -> dict:
    f = flatten(rec)
    email = to_str(pick(f, "email", "mail", "emailaddress"), "email", required=False)
    if email and "@" not in email:
        raise RecordError(f"invalid email: {email!r}")
    return {
        "shop_id": shop_id,
        "client_id": to_int(pick(f, "clientid", "customerid", "buyerid", "userid", "id"), "client_id"),
        "full_name": _full_name(f),
        "email": email.lower() if email else None,
        "city": to_str(pick(f, "city", "town", "locality"), "city", required=False),
        "segment": to_str(pick(f, "segment", "clientsegment", "customersegment", "tier", "customertype"),
                          "segment", required=False) or "regular",
        "updated_at": _updated_at(f),
    }


def normalize_seller(rec: dict, shop_id: int) -> dict:
    f = flatten(rec)
    hired = pick(f, "hiredat", "hiredate", "hired", "startdate", "employedsince")
    return {
        "shop_id": shop_id,
        "seller_id": to_int(pick(f, "sellerid", "managerid", "employeeid", "salesmanid", "staffid", "id"), "seller_id"),
        "full_name": _full_name(f),
        "region": to_str(pick(f, "region", "area", "territory", "district"), "region", required=False),
        "hired_at": to_dt(hired, "hired_at").date() if hired is not None else None,
        "updated_at": _updated_at(f),
    }


def normalize_product(rec: dict, shop_id: int) -> dict:
    f = flatten(rec)
    category = pick(f, "category", "categoryname", "group", "productgroup")
    subcategory = pick(f, "subcategory", "subcat", "subgroup")
    path = pick(f, "categorypath", "categories", "categorytree")
    if path is None and category is not None and re.search(r"[/>|]", str(category)):
        path = category  # «Электроника / Смартфоны» в поле group
    if path is not None:
        parts = [p.strip() for p in re.split(r"[/>|]", str(path)) if p.strip()]
        category = parts[0] if parts else category
        subcategory = parts[1] if len(parts) > 1 else subcategory
    price = to_decimal(pick(f, "price", "retailprice", "saleprice", "unitprice"), "price")
    cost_key = pick_key(f, "costprice", "purchaseprice", "buyprice", "selfcost", "cost", "wholesaleprice")
    if cost_key is None:
        raise RecordError("missing cost_price")
    cost = to_decimal(f[cost_key], "cost_price")
    if price < 0 or cost < 0:
        raise RecordError("price and cost_price must be >= 0")
    attrs = f.get("attributes") if isinstance(f.get("attributes"), dict) else {}
    brand = to_str(pick(f, "brand", "attributesbrand", "vendor", "manufacturer"), "brand", required=False)
    unit = to_str(pick(f, "unit", "attributesunit", "measure", "uom"), "unit", required=False)
    attributes = {**attrs, **({"brand": brand} if brand else {}), **({"unit": unit} if unit else {})}
    return {
        "shop_id": shop_id,
        "product_id": to_str(pick(f, "productid", "sku", "article", "itemid", "goodid", "id"), "product_id"),
        "name": to_str(pick(f, "name", "title", "productname", "caption"), "name"),
        "category": to_str(category, "category", required=False) or "uncategorized",
        "subcategory": to_str(subcategory, "subcategory", required=False) or "",
        "price": q2(price), "cost_price": q2(cost),
        "currency": (to_str(pick(f, "currency", "currencycode", "curr"), "currency", required=False, max_len=3) or "RUB").upper(),
        "attributes": attributes,
        "updated_at": _updated_at(f),
    }


# ---------------------------------------------------------------------------- orders
_ITEM_KEYS = ("items", "lines", "positions", "orderitems", "products", "goods", "cart", "orderlines", "rows")


def _normalize_item(raw: Any, idx: int) -> dict:
    if not isinstance(raw, dict):
        raise RecordError(f"items[{idx}] must be an object")
    f = flatten(raw)
    qty = to_int(pick(f, "qty", "quantity", "count", "cnt", "pcs", "units"), f"items[{idx}].qty")
    if qty < 1:
        raise RecordError(f"items[{idx}].qty must be >= 1")
    minor = pick(f, "priceminor", "pricecents", "pricekopecks")
    price = (to_decimal(minor, "price") / 100) if minor is not None else \
        to_decimal(pick(f, "price", "unitprice", "priceperunit", "itemprice"), f"items[{idx}].price")
    if price < 0:
        raise RecordError(f"items[{idx}].price must be >= 0")
    pct_key = pick_key(f, "discountpercent", "discountpct", "discountprc", "salepct", "salepercent", "percentoff")
    rate_key = pick_key(f, "discount", "discountrate", "discountshare", "sale")
    if pct_key:
        discount = to_rate(f[pct_key], f"items[{idx}].discount", percent_hint=True)
    elif rate_key:
        discount = to_rate(f[rate_key], f"items[{idx}].discount")
    else:
        discount = Decimal(0)
    return {
        "product_id": to_str(pick(f, "productid", "sku", "article", "itemid", "goodid", "id"), f"items[{idx}].product_id", max_len=64),
        "qty": qty, "price": q2(price), "discount": discount.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP),
    }


def normalize_order_event(rec: dict, shop_id: int) -> dict:
    """Канонический JSON события для Kafka (ТЗ 2.3). Возвращает JSON-совместимый dict."""
    f = flatten(rec)
    order_id = to_str(pick(f, "orderid", "ordernumber", "orderno", "number", "id"), "order_id", max_len=64)
    event_type = map_event_type(pick(f, "eventtype", "type", "status", "orderstatus", "eventstatus", "event", "action", "state"))
    event_ts = to_dt(pick(f, "eventts", "eventtime", "eventdatetime", "timestamp", "ts", "datetime",
                          "createdat", "occurredat", "eventat", "time", "date"), "event_ts")
    if event_ts > datetime.now(UTC) + timedelta(days=1):
        raise RecordError("event_ts is in the future")

    raw_items = next((f[k] for k in _ITEM_KEYS if isinstance(f.get(k), list)), None)
    if not raw_items:
        raise RecordError("order has no items")
    if len(raw_items) > 100:
        raise RecordError("too many items")
    items = [_normalize_item(it, i) for i, it in enumerate(raw_items)]

    expected = sum((q2(i["qty"] * i["price"] * (1 - i["discount"])) for i in items), Decimal(0))
    total_raw = pick(f, "totalamount", "total", "ordertotal", "orderamount", "sum", "totalsum",
                     "amountdue", "paymentamount", "totalprice", "grandtotal")
    if total_raw is not None:
        total = to_decimal(total_raw, "total_amount")
        if abs(total - expected) > CENT * (len(items) + 1):
            raise RecordError(f"total_amount {total} does not match items ({expected})")
    else:
        total = expected

    raw_eid = pick(f, "eventid", "messageid", "messageguid", "guid", "uuid", "eventuuid")
    if raw_eid is not None:
        try:
            event_id = str(uuid.UUID(str(raw_eid)))
        except ValueError:
            event_id = str(uuid.uuid5(_NS, str(raw_eid)))
    else:  # детерминированно: повтор того же события даёт тот же event_id
        event_id = str(uuid.uuid5(_NS, f"{shop_id}|{order_id}|{event_type}|{event_ts.isoformat()}"))

    return {
        "event_id": event_id,
        "event_type": event_type,
        "order_id": order_id,
        "shop_id": shop_id,
        "event_ts": iso_z(event_ts),
        "client_id": to_int(pick(f, "clientid", "customerid", "buyerid", "userid"), "client_id"),
        "seller_id": to_int(pick(f, "sellerid", "managerid", "employeeid", "salesmanid", "salesrepid", "cashierid", "staffid"), "seller_id"),
        "items": [{"product_id": i["product_id"], "qty": i["qty"], "price": float(i["price"]),
                   "discount": float(i["discount"])} for i in items],
        "payment_type": map_payment(pick(f, "paymenttype", "paymentmethod", "paymethod", "paytype", "payment")),
        "total_amount": float(q2(total)),
    }
