import os


def _req(name: str) -> str:
    try:
        return os.environ[name]
    except KeyError:
        raise RuntimeError(f"Environment variable {name} is not set (define it in .env)") from None



def _f(name: str) -> float:
    return float(_req(name))


def _i(name: str) -> int:
    return int(_req(name))


INGEST_URL = _req("INGEST_URL").rstrip("/")
TOKEN_TEMPLATE = _req("TOKEN_TEMPLATE")  # dev-токены из postgres/init

SHOPS_COUNT = _i("SHOPS_COUNT")
# Расписание: справочники (shops/clients/sellers/products) и поток событий
MASTER_INTERVAL_SEC = _f("MASTER_INTERVAL_SEC")
EVENTS_INTERVAL_SEC = _f("EVENTS_INTERVAL_SEC")

# Объёмы
CLIENTS_PER_SHOP = _i("CLIENTS_PER_SHOP")
SELLERS_PER_SHOP = _i("SELLERS_PER_SHOP")
PRODUCTS_PER_SHOP = _i("PRODUCTS_PER_SHOP")
ORDERS_PER_MINUTE = _f("ORDERS_PER_MINUTE")        # новых заказов в минуту на магазин (до сезонности)
MASTER_CHANGE_SHARE = _f("MASTER_CHANGE_SHARE")    # доля изменяемых записей при суточном обновлении

# Жизненный цикл заказов
PAID_RATE = _f("PAID_RATE")
CANCEL_RATE = _f("CANCEL_RATE")
RETURN_RATE = _f("RETURN_RATE")

# «Грязные» данные (0 - выключено)
DUPLICATE_RATE = _f("DUPLICATE_RATE")
LATE_RATE = _f("LATE_RATE")
INVALID_RATE = _f("INVALID_RATE")

# Загрузка истории перед обычным режимом (0 - отключено)
BACKFILL_DAYS = _f("BACKFILL_DAYS")
BACKFILL_STEP_SEC = _i("BACKFILL_STEP_SEC")
BACKFILL_BATCH = _i("BACKFILL_BATCH")

METRICS_PORT = _i("METRICS_PORT")
