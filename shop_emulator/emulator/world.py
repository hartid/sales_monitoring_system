"""Состояние «внутри магазина»: справочники и жизненный цикл заказов."""
from __future__ import annotations

import copy
import random
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

from . import config as cfg
from . import metrics

UTC = timezone.utc

MALE = ["Иван", "Пётр", "Алексей", "Дмитрий", "Сергей", "Андрей", "Михаил", "Николай", "Олег", "Артём"]
FEMALE = ["Анна", "Мария", "Елена", "Ольга", "Наталья", "Татьяна", "Ирина", "Светлана", "Юлия", "Екатерина"]
SURNAMES = ["Иванов", "Петров", "Сидоров", "Смирнов", "Кузнецов", "Попов", "Васильев", "Соколов", "Морозов", "Волков"]
CITIES = ["Москва", "Санкт-Петербург", "Казань", "Екатеринбург", "Новосибирск", "Самара", "Нижний Новгород", "Краснодар"]
REGIONS = ["Центр", "Северо-Запад", "Поволжье", "Урал", "Сибирь", "Юг"]
SEGMENTS = ["regular", "regular", "regular", "vip", "new", "wholesale"]
DOMAINS = ["example.com", "mail.test", "shop.test"]

# категория -> (подкатегория -> типы товаров), бренды, диапазон цены
CATALOG = {
    "Электроника": ({"Смартфоны": ["Смартфон"], "Наушники": ["Наушники", "Гарнитура"], "Ноутбуки": ["Ноутбук"]},
                    ["Aurora", "Nexa", "Volta", "Kiro"], (3000, 90000)),
    "Бытовая техника": ({"Кухня": ["Чайник", "Блендер", "Мультиварка"], "Уборка": ["Пылесос", "Робот-пылесос"]},
                        ["Domus", "Cleo", "Brava"], (1500, 40000)),
    "Одежда": ({"Верхняя одежда": ["Куртка", "Пальто"], "Обувь": ["Кроссовки", "Ботинки"]},
               ["Nord", "Urbano", "Stride"], (1200, 15000)),
    "Продукты": ({"Бакалея": ["Кофе", "Чай", "Макароны"], "Сладости": ["Шоколад", "Печенье"]},
                 ["Zerno", "Sladko", "Fermer"], (80, 1500)),
    "Спорт": ({"Фитнес": ["Гантели", "Коврик"], "Туризм": ["Рюкзак", "Палатка"]},
              ["Titan", "Alpex", "Move"], (500, 25000)),
}
DISCOUNTS = [0, 0, 0, 0, 0.05, 0.1, 0.1, 0.15, 0.2]
PAYMENTS = ["card", "card", "card", "cash", "online", "sbp", "credit"]
HOUR_FACTOR = [0.2, 0.15, 0.1, 0.1, 0.1, 0.2, 0.4, 0.6, 0.8, 1.0, 1.1, 1.2,
               1.3, 1.2, 1.1, 1.1, 1.2, 1.3, 1.5, 1.7, 1.8, 1.5, 1.0, 0.5]


def now_utc() -> datetime:
    return datetime.now(UTC)


@dataclass
class Order:
    order_id: str
    client_id: int
    seller_id: int
    items: list[dict]
    payment_type: str
    total_amount: float


@dataclass
class ShopWorld:
    shop_id: int
    rnd: random.Random = field(init=False)
    live_rnd: random.Random = field(init=False)
    shop: dict = field(init=False)
    clients: dict[int, dict] = field(default_factory=dict)
    sellers: dict[int, dict] = field(default_factory=dict)
    products: dict[str, dict] = field(default_factory=dict)
    pending: list[Order] = field(default_factory=list)   # создан, ждёт оплаты
    fates: list[tuple[int, str, Order]] = field(default_factory=list)  # (tick, cancelled|returned, order)
    tick_no: int = 0

    def __post_init__(self):
        self.rnd = random.Random(self.shop_id * 7919)   # справочники: детерминированы
        self.live_rnd = random.Random()                   # «живые» заказы: каждый запуск разные id
        self.shop = {"shop_id": self.shop_id, "name": f"Магазин №{self.shop_id}",
                     "commission_rate": round(self.rnd.uniform(0.06, 0.15), 3), "currency": "RUB",
                     "created_at": now_utc(), "updated_at": now_utc()}
        for _ in range(cfg.CLIENTS_PER_SHOP):
            self._new_client()
        for _ in range(cfg.SELLERS_PER_SHOP):
            self._new_seller()
        for _ in range(cfg.PRODUCTS_PER_SHOP):
            self._new_product()

    # ----------------------------------------------------------------- справочники
    def _person(self) -> str:
        if self.rnd.random() < 0.5:
            return f"{self.rnd.choice(SURNAMES)} {self.rnd.choice(MALE)}"
        return f"{self.rnd.choice(SURNAMES)}а {self.rnd.choice(FEMALE)}"

    def _new_client(self) -> dict:
        cid = max(self.clients, default=10_000 * self.shop_id) + 1
        self.clients[cid] = {"client_id": cid, "full_name": self._person(),
                             "email": f"user{cid}@{self.rnd.choice(DOMAINS)}", "city": self.rnd.choice(CITIES),
                             "segment": self.rnd.choice(SEGMENTS), "updated_at": now_utc()}
        return self.clients[cid]

    def _new_seller(self) -> dict:
        sid = max(self.sellers, default=100 * self.shop_id) + 1
        hired = date.today() - timedelta(days=self.rnd.randint(30, 2500))
        self.sellers[sid] = {"seller_id": sid, "full_name": self._person(), "region": self.rnd.choice(REGIONS),
                             "hired_at": hired, "updated_at": now_utc()}
        return self.sellers[sid]

    def _new_product(self) -> dict:
        n = len(self.products) + 1
        category = self.rnd.choice(list(CATALOG))
        subs, brands, (lo, hi) = CATALOG[category]
        sub = self.rnd.choice(list(subs))
        brand = self.rnd.choice(brands)
        price = round(self.rnd.uniform(lo, hi), 2)
        pid = f"p-{n}"
        self.products[pid] = {
            "product_id": pid, "name": f"{self.rnd.choice(subs[sub])} {brand} {self.rnd.randint(10, 99)}{self.rnd.choice('ABCXZ')}",
            "category": category, "subcategory": sub, "price": price,
            "cost_price": round(price * self.rnd.uniform(0.5, 0.8), 2), "currency": "RUB",
            "brand": brand, "unit": "шт", "updated_at": now_utc()}
        return self.products[pid]

    def initial_load(self) -> dict[str, list[dict]]:
        now = now_utc()
        for coll in (self.clients, self.sellers, self.products):
            for r in coll.values():
                r["updated_at"] = now
        self.shop["updated_at"] = now
        return self._snapshot(list(self.clients.values()), list(self.sellers.values()), list(self.products.values()))

    def daily_update(self) -> dict[str, list[dict]]:
        """Изменяет часть записей и добавляет новые; возвращает только изменённое."""
        now = now_utc()
        share = cfg.MASTER_CHANGE_SHARE
        changed_c, changed_s, changed_p = [], [], []
        for c in self.clients.values():
            if self.rnd.random() < share:
                c.update(city=self.rnd.choice(CITIES), segment=self.rnd.choice(SEGMENTS), updated_at=now)
                changed_c.append(c)
        for s in self.sellers.values():
            if self.rnd.random() < share:
                s.update(region=self.rnd.choice(REGIONS), updated_at=now)
                changed_s.append(s)
        for p in self.products.values():
            if self.rnd.random() < share:
                ratio = p["cost_price"] / p["price"]
                p["price"] = round(p["price"] * self.rnd.uniform(0.9, 1.15), 2)
                p["cost_price"] = round(p["price"] * ratio, 2)
                p["updated_at"] = now
                changed_p.append(p)
        changed_c += [self._new_client() for _ in range(max(1, int(len(self.clients) * 0.03)))]
        changed_p += [self._new_product() for _ in range(max(1, int(len(self.products) * 0.03)))]
        if self.rnd.random() < 0.3:
            changed_s.append(self._new_seller())
        if self.rnd.random() < 0.2:
            self.shop["commission_rate"] = round(min(0.2, max(0.05, self.shop["commission_rate"] + self.rnd.choice([-0.005, 0.005]))), 3)
        self.shop["updated_at"] = now
        return self._snapshot(changed_c, changed_s, changed_p)

    def _snapshot(self, clients, sellers, products) -> dict[str, list[dict]]:
        return {"shops": [copy.deepcopy(self.shop)], "sellers": copy.deepcopy(sellers),
                "clients": copy.deepcopy(clients), "products": copy.deepcopy(products)}

    # -------------------------------------------------------------------- заказы
    def _event(self, etype: str, order: Order, ts: datetime, rnd: random.Random) -> dict:
        return {"event_id": str(uuid.UUID(int=rnd.getrandbits(128), version=4)), "event_type": etype,
                "order_id": order.order_id, "shop_id": self.shop_id, "event_ts": ts, "client_id": order.client_id,
                "seller_id": order.seller_id, "items": copy.deepcopy(order.items),
                "payment_type": order.payment_type, "total_amount": order.total_amount}

    def _new_order(self, rnd: random.Random) -> Order:
        items = []
        for pid in rnd.sample(list(self.products), k=min(len(self.products), rnd.randint(1, 4))):
            items.append({"product_id": pid, "qty": rnd.randint(1, 5),
                          "price": self.products[pid]["price"], "discount": rnd.choice(DISCOUNTS)})
        total = round(sum(round(i["qty"] * i["price"] * (1 - i["discount"]), 2) for i in items), 2)
        return Order(f"{self.shop_id}-{rnd.getrandbits(48):012x}", rnd.choice(list(self.clients)),
                     rnd.choice(list(self.sellers)), items, rnd.choice(PAYMENTS), total)

    def tick(self, now: datetime, interval: float, rnd: random.Random | None = None,
             slot: int | None = None) -> list[dict]:
        """События за один интервал: сначала сторно/оплаты прошлых заказов, потом новые заказы.

        Для загрузки истории передаются rnd (seed от магазина и слота) и номер слота: тогда результат
        полностью детерминирован, и повторный запуск эмулятора даёт те же event_id/order_id/время
        (дубли схлопываются в ClickHouse, история не удваивается).
        """
        rnd = rnd or self.live_rnd
        if slot is None:
            self.tick_no += 1
            slot = self.tick_no
        else:
            self.tick_no = slot
        spread = max(1.0, interval * 0.8)

        def ts() -> datetime:
            return now - timedelta(seconds=rnd.uniform(0, spread))

        events: list[dict] = []
        due = [f for f in self.fates if f[0] <= slot]
        self.fates = [f for f in self.fates if f[0] > slot]
        for _, kind, order in due:
            events.append(self._event(f"order_{kind}", order, ts(), rnd))

        waiting, self.pending = self.pending, []
        for order in waiting:
            if rnd.random() > cfg.PAID_RATE:
                continue  # заказ так и не оплачен
            events.append(self._event("order_paid", order, ts(), rnd))
            roll = rnd.random()
            if roll < cfg.CANCEL_RATE:
                self.fates.append((slot + rnd.randint(1, 3), "cancelled", order))
            elif roll < cfg.CANCEL_RATE + cfg.RETURN_RATE:
                self.fates.append((slot + rnd.randint(2, 6), "returned", order))

        factor = HOUR_FACTOR[now.hour] * (1.3 if now.weekday() >= 5 else 1.0)
        lam = cfg.ORDERS_PER_MINUTE * (interval / 60.0) * factor
        for _ in range(max(0, round(rnd.gauss(lam, lam ** 0.5)))):
            order = self._new_order(rnd)
            self.pending.append(order)
            events.append(self._event("order_created", order, ts(), rnd))
        return events

    def add_noise(self, events: list[dict], rnd: random.Random | None = None) -> list[dict]:
        """Дубли, опоздавшие и некорректные события (флаги в config)."""
        rnd = rnd or self.live_rnd
        sid = str(self.shop_id)
        out = []
        for ev in events:
            if rnd.random() < cfg.LATE_RATE:
                ev["event_ts"] -= timedelta(minutes=rnd.randint(10, 120))
                metrics.NOISE.labels(sid, "late").inc()
            if rnd.random() < cfg.INVALID_RATE:
                ev = copy.deepcopy(ev)
                bad = rnd.choice(["qty", "items", "type", "total"])
                if bad == "qty":
                    ev["items"][0]["qty"] = -1
                elif bad == "items":
                    ev["items"] = []
                elif bad == "type":
                    ev["event_type"] = "order_teleported"
                else:
                    ev["total_amount"] = round(ev["total_amount"] * 3 + 1, 2)
                metrics.NOISE.labels(sid, "invalid").inc()
            out.append(ev)
            if rnd.random() < cfg.DUPLICATE_RATE:
                out.append(copy.deepcopy(ev))
                metrics.NOISE.labels(sid, "duplicate").inc()
        return out
