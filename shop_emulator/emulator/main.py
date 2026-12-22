"""Эмулятор внешних магазинов: шлёт данные в ingest-api только через публичный HTTP.

Режимы:
  1. старт: полная загрузка справочников (shops, sellers, clients, products);
  2. backfill: быстрая загрузка истории заказов за BACKFILL_DAYS дней (виртуальное время, большие пачки);
  3. обычный режим: справочники раз в MASTER_INTERVAL_SEC, события заказов раз в EVENTS_INTERVAL_SEC.
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from datetime import datetime, timezone

import httpx
from prometheus_client import start_http_server

from . import config as cfg
from . import metrics as m
from .dialects import dialect_for
from .world import ShopWorld, now_utc

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("emulator")

CHUNK = 100
MASTER_ORDER = ("shops", "sellers", "clients", "products")  # порядок отправки


class Shop:
    def __init__(self, shop_id: int):
        self.world = ShopWorld(shop_id)
        self.dialect = dialect_for(shop_id)
        self.token = cfg.TOKEN_TEMPLATE.format(shop_id=shop_id)
        self.id = shop_id
        self.sid = str(shop_id)

    async def post(self, http: httpx.AsyncClient, path: str, payload, retries: int = 5) -> dict | None:
        for attempt in range(1, retries + 1):
            t0 = time.perf_counter()
            try:
                r = await http.post(f"{cfg.INGEST_URL}/api/v1/ingest/{path}", json=payload,
                                    headers=self.dialect.headers(self.token))
                m.HTTP_DURATION.labels(path).observe(time.perf_counter() - t0)
                m.HTTP_REQUESTS.labels(self.sid, path, str(r.status_code)).inc()
                if r.status_code < 300:
                    return r.json()
                if r.status_code == 422:  # все записи отклонены валидацией - повторять бессмысленно
                    log.warning("shop %s /%s: 422 %s", self.id, path, r.text[:300])
                    return None
                log.warning("shop %s /%s: HTTP %s %s", self.id, path, r.status_code, r.text[:200])
            except httpx.HTTPError as e:
                m.HTTP_REQUESTS.labels(self.sid, path, "error").inc()
                log.warning("shop %s /%s: %s (attempt %d)", self.id, path, e.__class__.__name__, attempt)
            await asyncio.sleep(min(2 ** attempt, 30))
        m.SEND_ERRORS.labels(self.sid, path).inc()
        log.error("shop %s /%s: gave up", self.id, path)
        return None

    async def send_master(self, http: httpx.AsyncClient, data: dict[str, list[dict]]) -> None:
        for kind in MASTER_ORDER:
            render = getattr(self.dialect, kind[:-1])  # shops -> shop, clients -> client ...
            records = [render(r) for r in data[kind]]
            for i in range(0, len(records), CHUNK):
                chunk = records[i:i + CHUNK]
                res = await self.post(http, kind, self.dialect.wrap(kind, self.id, chunk))
                m.RECORDS_SENT.labels(self.sid, kind, "live").inc(len(chunk))
                if res:
                    m.RECORDS_REJECTED.labels(self.sid, kind).inc(res.get("rejected", 0))
            log.info("shop %s [%s]: sent %d %s", self.id, self.dialect.name, len(records), kind)
        m.LAST_MASTER_LOAD.labels(self.sid).set_to_current_time()

    async def send_events(self, http: httpx.AsyncClient, events: list[dict], phase: str) -> dict | None:
        if not events:
            return None
        for e in events:
            m.EVENTS_GENERATED.labels(self.sid, e["event_type"], phase).inc()
        records = [self.dialect.order_event(e) for e in events]
        res = await self.post(http, "orders", self.dialect.wrap("orders", self.id, records))
        m.RECORDS_SENT.labels(self.sid, "orders", phase).inc(len(records))
        if res:
            m.RECORDS_REJECTED.labels(self.sid, "orders").inc(res.get("rejected", 0))
        return res

    async def live_tick(self, http: httpx.AsyncClient, interval: float) -> None:
        events = self.world.add_noise(self.world.tick(now_utc(), interval))
        res = await self.send_events(http, events, "live")
        m.LAST_EVENTS_TICK.labels(self.sid).set_to_current_time()
        if res:
            log.info("shop %s [%s]: orders sent=%d accepted=%d rejected=%d", self.id, self.dialect.name,
                     len(events), res.get("accepted", 0), res.get("rejected", 0))

    async def backfill(self, http: httpx.AsyncClient) -> None:
        """История за BACKFILL_DAYS дней. Слот = интервал виртуального времени BACKFILL_STEP_SEC.

        Генерация детерминирована (seed = магазин + номер слота), поэтому повторный запуск не удваивает
        данные: те же event_id/order_id/время схлопываются в ClickHouse. Незавершённый текущий слот
        пропускается - его подхватывает обычный режим.
        """
        step = cfg.BACKFILL_STEP_SEC
        end_slot = int(time.time() // step)
        start_slot = end_slot - int(cfg.BACKFILL_DAYS * 86400 // step)
        total, sent, buf = max(1, end_slot - start_slot), 0, []
        log.info("shop %s: backfill %s days (%d slots)", self.id, cfg.BACKFILL_DAYS, total)
        for n, slot in enumerate(range(start_slot, end_slot), start=1):
            rnd = random.Random(f"{self.id}:{slot}")
            at = datetime.fromtimestamp((slot + 1) * step, tz=timezone.utc)
            buf += self.world.add_noise(self.world.tick(at, step, rnd=rnd, slot=slot), rnd=rnd)
            if len(buf) >= cfg.BACKFILL_BATCH:
                await self.send_events(http, buf, "backfill")
                sent, buf = sent + len(buf), []
            m.BACKFILL_PROGRESS.labels(self.sid).set(n / total)
            if n % 96 == 0:
                log.info("shop %s: backfill %d%% (%d events sent)", self.id, 100 * n // total, sent)
                await asyncio.sleep(0)
        if buf:
            await self.send_events(http, buf, "backfill")
            sent += len(buf)
        self.world.tick_no = end_slot
        m.BACKFILL_PROGRESS.labels(self.sid).set(1)
        log.info("shop %s: backfill done, %d events", self.id, sent)


async def every(interval: float, job, *, first_delay: float = 0.0):
    """Запуск job каждые interval секунд без накопления дрейфа."""
    await asyncio.sleep(first_delay)
    next_run = time.monotonic()
    while True:
        try:
            await job()
        except Exception:  # noqa: BLE001
            log.exception("job failed")
        next_run += interval
        await asyncio.sleep(max(0.0, next_run - time.monotonic()))


async def main() -> None:
    start_http_server(cfg.METRICS_PORT)
    shops = [Shop(i) for i in range(1, cfg.SHOPS_COUNT + 1)]
    for s in shops:
        for ep in ("shops", "sellers", "clients", "products", "orders"):
            m.SEND_ERRORS.labels(s.sid, ep).inc(0)
        m.BACKFILL_PROGRESS.labels(s.sid).set(1 if cfg.BACKFILL_DAYS <= 0 else 0)
    log.info("emulator: %d shops, backfill %s d, master every %ss, events every %ss", len(shops), cfg.BACKFILL_DAYS,
             cfg.MASTER_INTERVAL_SEC, cfg.EVENTS_INTERVAL_SEC)
    master_ready = asyncio.Event()
    first = {"done": False}

    async with httpx.AsyncClient(timeout=60, limits=httpx.Limits(max_connections=20)) as http:
        async def master_job():
            if not first["done"]:
                await asyncio.gather(*(s.send_master(http, s.world.initial_load()) for s in shops))
                first["done"] = True
                master_ready.set()
            else:
                await asyncio.gather(*(s.send_master(http, s.world.daily_update()) for s in shops))

        async def events_job():
            await asyncio.gather(*(s.live_tick(http, cfg.EVENTS_INTERVAL_SEC) for s in shops))

        async def events_loop():
            await master_ready.wait()
            if cfg.BACKFILL_DAYS > 0:
                m.BACKFILL_RUNNING.set(1)
                t0 = time.monotonic()
                await asyncio.gather(*(s.backfill(http) for s in shops))
                m.BACKFILL_RUNNING.set(0)
                log.info("backfill finished in %.0fs, switching to live mode", time.monotonic() - t0)
            await every(cfg.EVENTS_INTERVAL_SEC, events_job)

        # Справочники: сразу при старте, затем раз в MASTER_INTERVAL_SEC.
        await asyncio.gather(every(cfg.MASTER_INTERVAL_SEC, master_job), events_loop())


if __name__ == "__main__":
    asyncio.run(main())
