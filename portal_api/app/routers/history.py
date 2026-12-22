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
    return {"sizes": sizes, "groups": groups, "target": TARGET,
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
