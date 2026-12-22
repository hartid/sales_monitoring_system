"""Данные бизнес-дашбордов из витрин ClickHouse с серверной фильтрацией по магазинам.

admin и analyst видят все магазины (или выбранные shop_ids), shop_owner - только свои действующие магазины:
чужие shop_ids приводят к 403, а подменить фильтр на клиенте нельзя. tech бизнес-данные не видит.
"""
import threading
from datetime import date, timedelta

import clickhouse_connect
from fastapi import APIRouter, Depends, HTTPException, Query, Request

from .. import config
from ..deps import require_roles

router = APIRouter(prefix="/api/analytics", tags=["analytics"])
VIEWER = Depends(require_roles("admin", "analyst", "shop_owner"))
_lock = threading.Lock()


def ch_client(request: Request):
    st = request.app.state
    if getattr(st, "ch", None) is None:
        with _lock:
            if getattr(st, "ch", None) is None:
                st.ch = clickhouse_connect.get_client(
                    host=config.CH_HOST, port=config.CH_PORT, username=config.CH_USER, password=config.CH_PASSWORD,
                    database=config.CH_DB, autogenerate_session_id=False)
    return st.ch


class Filters:
    """Параметры запроса + разрешённые магазины."""

    def __init__(self, request: Request, user: dict, date_from: date | None, date_to: date | None,
                 shop_ids: list[int] | None, brand: list[str] | None, category: list[str] | None):
        today = date.today()
        self.d2 = date_to or today
        self.d1 = date_from or (self.d2 - timedelta(days=6))
        if self.d1 > self.d2:
            raise HTTPException(422, "date_from позже date_to")
        if (self.d2 - self.d1).days > 366:
            raise HTTPException(422, "Период не может превышать 366 дней")
        self.brands, self.cats = brand or None, category or None
        self.shops: list[int] | None = None       # None = без ограничения по магазинам (admin/analyst)
        self.empty = False
        if user["role"] == "shop_owner":
            with request.app.state.pg.connection() as conn:
                owned = [r["shop_id"] for r in conn.execute(
                    "SELECT shop_id FROM portal_shops WHERE owner_id = %s AND status = 'active'", (user["user_id"],)).fetchall()]
            if shop_ids:
                if set(shop_ids) - set(owned):
                    raise HTTPException(403, "Нет доступа к указанным магазинам")
                owned = shop_ids
            self.shops, self.empty = owned, not owned
        else:
            self.shops = shop_ids or None

    def where(self, product: bool = False) -> tuple[str, dict]:
        parts, params = ["day BETWEEN {d1:Date} AND {d2:Date}"], {"d1": self.d1, "d2": self.d2}
        if self.shops is not None:
            parts.append("shop_id IN {shops:Array(UInt32)}")
            params["shops"] = self.shops
        if product and self.brands:
            parts.append("brand IN {brands:Array(String)}")
            params["brands"] = self.brands
        if product and self.cats:
            parts.append("category IN {cats:Array(String)}")
            params["cats"] = self.cats
        return " AND ".join(parts), params


def filters(request: Request, user: dict = VIEWER, date_from: date | None = None, date_to: date | None = None,
            shop_ids: list[int] | None = Query(default=None), brand: list[str] | None = Query(default=None),
            category: list[str] | None = Query(default=None)) -> Filters:
    return Filters(request, user, date_from, date_to, shop_ids, brand, category)


def rows(request: Request, sql: str, params: dict) -> list[dict]:
    return list(ch_client(request).query(sql, parameters=params).named_results())


def meta(f: Filters) -> dict:
    return {"date_from": f.d1, "date_to": f.d2, "shop_ids": f.shops}


# ------------------------------------------------------------------------------- SQL
SQL_KPI = ("SELECT toFloat64(sum(net_revenue)) AS revenue, toFloat64(sum(total_cost)) AS cost, "
           "toFloat64(sum(total_commission)) AS commission, toFloat64(sum(net_profit)) AS profit "
           "FROM mart_daily_product WHERE {w}")
SQL_ORDERS = ("SELECT toUInt64(sum(orders_cnt)) AS orders, toFloat64(sum(paid_revenue)) AS paid_revenue "
              "FROM mart_daily_shop WHERE {w}")
SQL_DAILY = ("SELECT day, toFloat64(sum(net_revenue)) AS revenue, toFloat64(sum(total_cost)) AS cost, "
             "toFloat64(sum(net_profit)) AS profit FROM mart_daily_product WHERE {w} GROUP BY day ORDER BY day")
SQL_TOP = ("SELECT shop_id, product_id, any(product_name) AS name, any(brand) AS brand_name, any(category) AS category_name, "
           "sum(units) AS units, toFloat64(sum(net_revenue)) AS revenue, toFloat64(sum(net_profit)) AS profit "
           "FROM mart_daily_product WHERE {w} GROUP BY shop_id, product_id ORDER BY revenue DESC LIMIT {{limit:UInt32}}")
SQL_GROUP = ("SELECT {col} AS name, toFloat64(sum(net_revenue)) AS revenue, toFloat64(sum(net_profit)) AS profit, "
             "sum(units) AS units FROM mart_daily_product WHERE {w} GROUP BY {col} ORDER BY revenue DESC LIMIT {{limit:UInt32}}")
SQL_SHOPS = ("SELECT m.shop_id AS shop_id, any(sh.sh_name) AS name, toUInt64(sum(m.orders_cnt)) AS orders, "
             "toFloat64(sum(m.net_revenue)) AS revenue, toFloat64(sum(m.net_profit)) AS profit, "
             "if(sum(m.orders_cnt) = 0, 0, round(toFloat64(sum(m.paid_revenue)) / sum(m.orders_cnt), 2)) AS avg_check "
             "FROM mart_daily_shop AS m LEFT JOIN (SELECT shop_id AS sh_id, name AS sh_name FROM dim_shop FINAL) AS sh "
             "ON m.shop_id = sh.sh_id WHERE {w} GROUP BY m.shop_id ORDER BY m.shop_id")
SQL_SEGMENTS = ("SELECT segment, region, toUInt64(sum(orders_cnt)) AS orders, toFloat64(sum(net_revenue)) AS revenue, "
                "if(sum(orders_cnt) = 0, 0, round(toFloat64(sum(paid_revenue)) / sum(orders_cnt), 2)) AS avg_check "
                "FROM mart_daily_segment WHERE {w} GROUP BY segment, region ORDER BY avg_check DESC")
SQL_SELLERS = ("SELECT shop_id, seller_id, any(seller_name) AS name, any(region) AS region, "
               "toUInt64(sum(orders_cnt)) AS orders, toFloat64(sum(net_revenue)) AS revenue, "
               "toFloat64(sum(net_profit)) AS profit, "
               "if(sum(orders_cnt) = 0, 0, round(toFloat64(sum(paid_revenue)) / sum(orders_cnt), 2)) AS avg_check "
               "FROM mart_daily_seller WHERE {w} GROUP BY shop_id, seller_id ORDER BY revenue DESC LIMIT {{limit:UInt32}}")


def _w(sql: str, f: Filters, product: bool = False, **fmt) -> tuple[str, dict]:
    where, params = f.where(product)
    return sql.format(w=where, **fmt), params


@router.get("/overview", summary="KPI и динамика по дням (Sales Overview)")
def overview(request: Request, f: Filters = Depends(filters)):
    if f.empty:
        return {**meta(f), "kpis": None, "daily": []}
    sql, p = _w(SQL_KPI, f, product=True)
    kpi = rows(request, sql, p)[0]
    if f.brands or f.cats:
        # The product mart has no distinct order count. Never mix unfiltered
        # shop KPIs with results for a particular product selection.
        sql, p = _w(SQL_DAILY, f, product=True)
        return {**meta(f), "kpis": kpi, "daily": rows(request, sql, p)}
    sql, p = _w(SQL_ORDERS, f)
    o = rows(request, sql, p)[0]
    sql, p = _w(SQL_DAILY, f, product=True)
    return {**meta(f), "kpis": {**kpi, "orders": o["orders"],
                               "avg_check": round(o["paid_revenue"] / o["orders"], 2) if o["orders"] else 0.0},
            "daily": rows(request, sql, p)}


@router.get("/top-products", summary="Топ товаров по выручке")
def top_products(request: Request, f: Filters = Depends(filters), limit: int = Query(default=10, ge=1, le=100)):
    if f.empty:
        return {**meta(f), "items": []}
    sql, p = _w(SQL_TOP, f, product=True)
    items = [{**{k: v for k, v in r.items() if k not in ("brand_name", "category_name")},
              "brand": r["brand_name"], "category": r["category_name"]}   # алиасы *_name: иначе перекрывают колонки в WHERE
             for r in rows(request, sql, {**p, "limit": limit})]
    return {**meta(f), "items": items}


@router.get("/categories", summary="Выручка по категориям")
def categories(request: Request, f: Filters = Depends(filters), limit: int = Query(default=20, ge=1, le=100)):
    if f.empty:
        return {**meta(f), "items": []}
    sql, p = _w(SQL_GROUP, f, product=True, col="category")
    return {**meta(f), "items": rows(request, sql, {**p, "limit": limit})}


@router.get("/brands", summary="Выручка по брендам")
def brands(request: Request, f: Filters = Depends(filters), limit: int = Query(default=10, ge=1, le=100)):
    if f.empty:
        return {**meta(f), "items": []}
    sql, p = _w(SQL_GROUP, f, product=True, col="brand")
    return {**meta(f), "items": rows(request, sql, {**p, "limit": limit})}


@router.get("/shops", summary="Сравнение магазинов")
def shops(request: Request, f: Filters = Depends(filters)):
    if f.empty:
        return {**meta(f), "items": []}
    where, p = f.where()
    sql = SQL_SHOPS.format(w=where.replace("day", "m.day").replace("shop_id IN", "m.shop_id IN"))
    return {**meta(f), "items": rows(request, sql, p)}


@router.get("/segments", summary="Средний чек по сегменту клиентов и региону")
def segments(request: Request, f: Filters = Depends(filters)):
    if f.empty:
        return {**meta(f), "items": []}
    sql, p = _w(SQL_SEGMENTS, f)
    return {**meta(f), "items": rows(request, sql, p)}


@router.get("/sellers", summary="Рейтинг продавцов (дашборд Sellers)")
def sellers(request: Request, f: Filters = Depends(filters), limit: int = Query(default=50, ge=1, le=500)):
    if f.empty:
        return {**meta(f), "items": []}
    sql, p = _w(SQL_SELLERS, f)
    return {**meta(f), "items": rows(request, sql, {**p, "limit": limit})}
