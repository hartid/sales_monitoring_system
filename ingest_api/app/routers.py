import logging
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pymongo.errors import PyMongoError

from . import normalize as nz
from .metrics import KAFKA_PUBLISHED, RECORDS, SHOP_MISMATCH, STORE_DURATION, STORE_ERRORS
from .auth import Principal, require_scope
from .storage import upsert_pg, upsert_products

log = logging.getLogger("ingest")
router = APIRouter(prefix="/api/v1/ingest", tags=["ingest"])

MASTER = Depends(require_scope("ingest:master"))
ORDERS = Depends(require_scope("ingest:orders"))
BODY = Body(..., description="Данные магазина в любом из поддерживаемых форматов (см. README)")


def _prepare(body: Any, principal: Principal, normalizer, entity: str) -> tuple[list[dict], list[dict]]:
    try:
        claimed, records = nz.unwrap(body)
        nz.check_shop(claimed, principal.shop_id)
    except nz.ShopMismatch as e:
        SHOP_MISMATCH.inc()
        raise HTTPException(403, str(e)) from None
    except nz.RecordError as e:
        raise HTTPException(422, str(e)) from None
    if not records:
        raise HTTPException(422, "no records in request")
    good, errors = [], []
    for i, rec in enumerate(records):
        try:
            if not isinstance(rec, dict):
                raise nz.RecordError("record must be an object")
            good.append(normalizer(rec, principal.shop_id))
        except (nz.RecordError, ValueError, TypeError, ArithmeticError) as e:
            errors.append({"index": i, "error": str(e)})
    sid = str(principal.shop_id)
    RECORDS.labels(sid, entity, "accepted").inc(len(good))
    RECORDS.labels(sid, entity, "rejected").inc(len(errors))
    if errors:
        log.warning("shop %s: rejected %d of %d records: %s", principal.shop_id, len(errors), len(records), errors[:3])
    if not good:
        raise HTTPException(422, {"accepted": 0, "rejected": len(errors), "errors": errors[:20]})
    return good, errors


def _result(good: list, errors: list, status: int = 200) -> JSONResponse:
    return JSONResponse({"accepted": len(good), "rejected": len(errors), "errors": errors[:20]}, status_code=status)


def _pg(request: Request, table: str, normalizer, body, principal) -> JSONResponse:
    good, errors = _prepare(body, principal, normalizer, table)
    try:
        with STORE_DURATION.labels("postgres").time():
            upsert_pg(request.app.state.pg, table, good)
    except Exception as e:  # noqa: BLE001
        STORE_ERRORS.labels("postgres").inc()
        log.exception("postgres write failed")
        raise HTTPException(503, f"postgres unavailable: {e.__class__.__name__}") from None
    return _result(good, errors)


@router.post("/shops", summary="Данные магазина -> PostgreSQL")
def ingest_shops(request: Request, body: Any = BODY, principal: Principal = MASTER):
    return _pg(request, "shops", nz.normalize_shop, body, principal)


@router.post("/clients", summary="Клиенты -> PostgreSQL")
def ingest_clients(request: Request, body: Any = BODY, principal: Principal = MASTER):
    return _pg(request, "clients", nz.normalize_client, body, principal)


@router.post("/sellers", summary="Продавцы -> PostgreSQL")
def ingest_sellers(request: Request, body: Any = BODY, principal: Principal = MASTER):
    return _pg(request, "sellers", nz.normalize_seller, body, principal)


@router.post("/products", summary="Товары -> MongoDB")
def ingest_products(request: Request, body: Any = BODY, principal: Principal = MASTER):
    good, errors = _prepare(body, principal, nz.normalize_product, "products")
    try:
        with STORE_DURATION.labels("mongo").time():
            upsert_products(request.app.state.mongo_products, good)
    except PyMongoError as e:
        STORE_ERRORS.labels("mongo").inc()
        log.exception("mongo write failed")
        raise HTTPException(503, f"mongo unavailable: {e.__class__.__name__}") from None
    return _result(good, errors)


@router.post("/orders", summary="События заказов -> Kafka (sales-events)")
def ingest_orders(request: Request, body: Any = BODY, principal: Principal = ORDERS):
    good, errors = _prepare(body, principal, nz.normalize_order_event, "orders")
    try:
        with STORE_DURATION.labels("kafka").time():
            request.app.state.publisher.publish(good)
    except Exception as e:  # noqa: BLE001
        STORE_ERRORS.labels("kafka").inc()
        log.exception("kafka publish failed")
        raise HTTPException(503, f"kafka unavailable: {e}") from None
    KAFKA_PUBLISHED.labels(request.app.state.publisher.topic).inc(len(good))
    return _result(good, errors, status=202)
