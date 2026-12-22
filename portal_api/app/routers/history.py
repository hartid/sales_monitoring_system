"""Bounded, opt-in synthetic archive, separate from operational marts."""
import os
from threading import Lock

from fastapi import APIRouter, Depends, HTTPException, Request

from ..deps import require_roles
from .analytics import ch_client

router = APIRouter(prefix="/api/history", tags=["history"])
TARGET = 1024**3
BATCH = 250000
lock = Lock()
DDL = """CREATE TABLE IF NOT EXISTS demo_history (
    id UInt64, purchased DateTime, shop UInt32, customer UInt64, product UInt32,
    city LowCardinality(String), channel LowCardinality(String), quantity UInt8,
    price_cents UInt32, discount_pct UInt8, paid_cents UInt64, receipt UUID
) ENGINE=MergeTree ORDER BY id"""
INSERT = """INSERT INTO demo_history
WITH number AS n, cityHash64(n) AS h, toUInt8(1+h%5) AS qty,
     toUInt32(1000+cityHash64(n,1)%500000) AS price, toUInt8(h%21) AS discount
SELECT n, toDateTime('2023-01-01 00:00:00') + toIntervalSecond(h%63158400),
       1+h%97, cityHash64(n,2)%500000, cityHash64(n,3)%30000,
       ['Москва','Казань','Омск','Тула'][1+cityHash64(n,4)%4],
       ['Онлайн','Магазин','Маркетплейс'][1+cityHash64(n,5)%3],
       qty, price, discount, intDiv(toUInt64(qty)*price*(100-discount),100),
       reinterpretAsUUID(sipHash128(n))
FROM numbers({start:UInt64},{size:UInt64})
SETTINGS max_threads=1, max_insert_threads=1, max_memory_usage=268435456"""


def stats(db):
    result = db.query("""SELECT table, sum(rows), sum(data_uncompressed_bytes), sum(bytes_on_disk)
        FROM system.parts WHERE active AND database=currentDatabase() GROUP BY table""").result_rows
    return {k: {"rows": r, "raw": u, "disk": d} for k, r, u, d in result}


@router.get("")
def report(request: Request, user=Depends(require_roles("admin", "tech"))):
    db = ch_client(request)
    sizes = stats(db)
    groups = []
    if "demo_history" in sizes:
        groups = list(db.query("""SELECT channel AS name, count() AS orders,
            round(sum(paid_cents)/100,2) AS revenue FROM demo_history
            GROUP BY channel ORDER BY name SETTINGS max_threads=1""").named_results())
    return {"demo_count": demo_count(db) if os.getenv("LITE_MODE") == "1" and user["role"] == "admin" else None, "sizes": sizes, "groups": groups, "target": TARGET,
            "generate": user["role"] == "admin" and os.getenv("LITE_MODE") == "1"}


@router.post("/batch")
def batch(request: Request, user=Depends(require_roles("admin"))):
    if os.getenv("LITE_MODE") != "1":
        raise HTTPException(403, "Только в Lite")
    if not lock.acquire(False):
        raise HTTPException(409, "Генерация уже выполняется")
    try:
        db = ch_client(request)
        db.command(DDL)
        size = stats(db).get("demo_history", {})
        if size.get("raw", 0) < TARGET:
            if size.get("rows", 0) >= 30000000:
                raise HTTPException(409, "Достигнут лимит записей")
            if db.command("SELECT free_space FROM system.disks WHERE name='default'") < 3 * TARGET:
                raise HTTPException(507, "В Docker свободно менее 3 ГиБ")
            db.command(INSERT, parameters={"start": size.get("rows", 0), "size": BATCH})
        return stats(db)["demo_history"]
    finally:
        lock.release()

def demo_count(db):
    original, added, total = db.query("""
        SELECT countIf(startsWith(order_id,'demo-') AND shop_id=1),
               countIf(startsWith(order_id,'lite12-')), count()
        FROM fact_sales SETTINGS max_threads=1
    """).result_rows[0]
    if original != 500 or total != original + added:
        return None
    if db.command("SELECT count() FROM dim_shop FINAL WHERE shop_id=1 AND name='Демо-магазин'") != 1:
        return None
    return added


@router.post("/sales")
def sales(request: Request, user=Depends(require_roles("admin"))):
    if os.getenv("LITE_MODE") != "1":
        raise HTTPException(403, "Только в Lite")
    if not lock.acquire(False):
        raise HTTPException(409, "Генерация уже выполняется")
    try:
        db = ch_client(request)
        count = demo_count(db)
        if count is None:
            raise HTTPException(409, "Требуется учебная база Lite")
        if not count:
            if db.command("SELECT free_space FROM system.disks WHERE name='default'") < TARGET:
                raise HTTPException(507, "В Docker свободно менее 1 ГиБ")
            db.command("""INSERT INTO fact_sales
                WITH toUInt16(1+cityHash64(number,1)%4) AS q
                SELECT concat('lite12-',toString(number)),1,generateUUIDv4(),1,
                now('UTC')-toIntervalSecond(cityHash64(number,2)%(toUInt64(toHour(now('UTC')))*3600+6*86400)),
                cityHash64(number,3)%10,cityHash64(number,4)%3,
                toString(cityHash64(number,5)%12),q,1000,0,
                q*1000,q*600,q*100,q*300,'paid','card', now()
                FROM numbers(100000) SETTINGS max_threads=1, max_insert_threads=1""")
        return {"rows": demo_count(db)}
    finally:
        lock.release()
