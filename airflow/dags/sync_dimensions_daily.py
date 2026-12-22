"""Раз в сутки переносит справочники shops / clients / sellers (PostgreSQL) и products (MongoDB)
в измерения ClickHouse (dim_shop, dim_client, dim_seller, dim_product).

Инкрементальность: водяной знак на серверном времени записи `ingested_at` (хранится в Airflow Variable)
с запасом OVERLAP. Повторная выгрузка одних и тех же строк безопасна: dim_* - ReplacingMergeTree(updated_at).
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import clickhouse_connect
import pendulum
import psycopg2
from airflow.decorators import dag, task
from airflow.models import Variable
from pymongo import MongoClient

log = logging.getLogger(__name__)
UTC = timezone.utc
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
OVERLAP = timedelta(minutes=10)
BATCH = 5000


def _ch():
    return clickhouse_connect.get_client(
        host=os.environ["CH_HOST"], port=int(os.environ["CH_PORT"]), username=os.environ["CH_USER"],
        password=os.environ["CH_PASSWORD"], database=os.environ["CH_DB"], autogenerate_session_id=False)


def _pg():
    return psycopg2.connect(os.environ["PG_DSN"])


def _mongo_products():
    return MongoClient(os.environ["MONGO_URI"], tz_aware=True)[os.environ["MONGO_DB"]]["products"]


def _get_wm(entity: str) -> datetime:
    return datetime.fromisoformat(Variable.get(f"dim_wm_{entity}", default_var=EPOCH.isoformat()))


def _set_wm(entity: str, wm: datetime) -> None:
    Variable.set(f"dim_wm_{entity}", wm.isoformat())


def _money(x) -> Decimal:
    return Decimal(str(x)).quantize(Decimal("0.01"))


def _pg_sync(entity: str, table: str, sql: str, ch_table: str, columns: list[str], convert) -> int:
    wm = _get_wm(entity)
    since = wm - OVERLAP
    ch, total, max_ing = _ch(), 0, wm
    with _pg() as conn, conn.cursor(name=f"sync_{entity}") as cur:
        cur.itersize = BATCH
        cur.execute(sql, (since,))
        buf = []
        for row in cur:
            max_ing = max(max_ing, row[-1])  # последним столбцом всегда идёт ingested_at
            buf.append(convert(row[:-1]))
            if len(buf) >= BATCH:
                ch.insert(ch_table, buf, column_names=columns)
                total += len(buf)
                buf = []
        if buf:
            ch.insert(ch_table, buf, column_names=columns)
            total += len(buf)
    _set_wm(entity, max_ing)
    log.info("%s: loaded %d rows into %s (watermark %s -> %s)", entity, total, ch_table, wm, max_ing)
    return total


@dag(
    dag_id="sync_dimensions_daily",
    description="PostgreSQL/MongoDB -> ClickHouse: shops, clients, sellers, products",
    schedule="@daily",
    start_date=pendulum.datetime(2026, 1, 1, tz="UTC"),
    catchup=False,
    max_active_runs=1,
    default_args={"retries": 3, "retry_delay": timedelta(minutes=1)},
    tags=["sales-monitoring", "dimensions"],
)
def sync_dimensions_daily():
    @task(retries=30, retry_delay=timedelta(seconds=30))
    def wait_for_sources() -> None:
        """При первом старте магазины могут ещё не успеть прислать справочники - ждём (retries)."""
        with _pg() as conn, conn.cursor() as cur:
            counts = {}
            for t in ("shops", "clients", "sellers"):
                cur.execute(f"SELECT count(*) FROM {t}")
                counts[t] = cur.fetchone()[0]
        counts["products"] = _mongo_products().estimated_document_count()
        log.info("source row counts: %s", counts)
        empty = [k for k, v in counts.items() if v == 0]
        if empty:
            raise RuntimeError(f"sources are still empty: {empty}")

    @task
    def sync_shops() -> int:
        return _pg_sync(
            "shops", "shops",
            "SELECT shop_id, name, commission_rate, currency, created_at, updated_at, ingested_at "
            "FROM shops WHERE ingested_at >= %s ORDER BY ingested_at",
            "dim_shop", ["shop_id", "name", "commission_rate", "currency", "created_at", "updated_at"],
            lambda r: [r[0], r[1], Decimal(r[2]), r[3].strip(), r[4], r[5]])

    @task
    def sync_clients() -> int:
        return _pg_sync(
            "clients", "clients",
            "SELECT shop_id, client_id, full_name, email, city, segment, updated_at, ingested_at "
            "FROM clients WHERE ingested_at >= %s ORDER BY ingested_at",
            "dim_client", ["shop_id", "client_id", "full_name", "email", "city", "segment", "updated_at"],
            lambda r: [r[0], r[1], r[2], r[3] or "", r[4] or "", r[5] or "", r[6]])

    @task
    def sync_sellers() -> int:
        return _pg_sync(
            "sellers", "sellers",
            "SELECT shop_id, seller_id, full_name, region, hired_at, updated_at, ingested_at "
            "FROM sellers WHERE ingested_at >= %s ORDER BY ingested_at",
            "dim_seller", ["shop_id", "seller_id", "full_name", "region", "hired_at", "updated_at"],
            lambda r: [r[0], r[1], r[2], r[3] or "", r[4], r[5]])

    @task
    def sync_products() -> int:
        wm = _get_wm("products")
        since = wm - OVERLAP
        cols = ["shop_id", "product_id", "name", "category", "subcategory", "brand", "unit", "price", "cost_price",
                "currency", "updated_at"]
        ch, total, max_ing, buf = _ch(), 0, wm, []
        for d in _mongo_products().find({"ingested_at": {"$gte": since}}).sort("ingested_at", 1):
            max_ing = max(max_ing, d["ingested_at"])
            attrs = d.get("attributes") or {}
            buf.append([int(d["shop_id"]), d["product_id"], d["name"], d.get("category") or "uncategorized",
                        d.get("subcategory") or "", attrs.get("brand") or "", attrs.get("unit") or "",
                        _money(d["price"]), _money(d["cost_price"]), d.get("currency", "RUB"), d["updated_at"]])
            if len(buf) >= BATCH:
                ch.insert("dim_product", buf, column_names=cols)
                total, buf = total + len(buf), []
        if buf:
            ch.insert("dim_product", buf, column_names=cols)
            total += len(buf)
        _set_wm("products", max_ing)
        log.info("products: loaded %d rows into dim_product (watermark %s -> %s)", total, wm, max_ing)
        return total

    @task
    def quality_checks() -> None:
        """Количество ключей в dim_* должно сходиться с источниками (с поправкой на гонку записи)."""
        ch = _ch()
        problems = []

        def verify(entity: str, ch_table: str, src_total: int, src_upto_wm: int) -> None:
            in_ch = ch.query(f"SELECT count() FROM (SELECT 1 FROM {ch_table} FINAL)").result_rows[0][0]
            log.info("%s: source<=wm=%d, source total=%d, clickhouse=%d", entity, src_upto_wm, src_total, in_ch)
            if not src_upto_wm <= in_ch <= src_total:
                problems.append(f"{ch_table}: clickhouse={in_ch}, expected between {src_upto_wm} and {src_total}")

        with _pg() as conn, conn.cursor() as cur:
            for entity, ch_table in (("shops", "dim_shop"), ("clients", "dim_client"), ("sellers", "dim_seller")):
                cur.execute(f"SELECT count(*) FROM {entity}")
                total = cur.fetchone()[0]
                cur.execute(f"SELECT count(*) FROM {entity} WHERE ingested_at <= %s", (_get_wm(entity),))
                verify(entity, ch_table, total, cur.fetchone()[0])
        coll = _mongo_products()
        verify("products", "dim_product", coll.count_documents({}),
               coll.count_documents({"ingested_at": {"$lte": _get_wm("products")}}))

        try:  # информационная проверка: не должна валить DAG
            orphans = ch.query(
                "SELECT count() FROM (SELECT DISTINCT shop_id, product_id FROM fact_sales) AS f "
                "LEFT ANTI JOIN (SELECT shop_id, product_id FROM dim_product FINAL) AS p "
                "ON f.shop_id = p.shop_id AND f.product_id = p.product_id").result_rows[0][0]
            if orphans:
                log.warning("fact_sales references %d products missing from dim_product", orphans)
        except Exception:  # noqa: BLE001
            log.exception("orphan check skipped")
        if problems:
            raise RuntimeError("; ".join(problems))

    syncs = [sync_shops(), sync_clients(), sync_sellers(), sync_products()]
    wait_for_sources() >> syncs >> quality_checks()


sync_dimensions_daily()
