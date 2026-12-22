"""Only for an isolated, empty Compose project using the dev tokens."""
import os
import runpy
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx

root = Path(__file__).resolve().parents[1]
runpy.run_path(str(root / "tests/conftest.py"))
sys.path.insert(0, str(root / "shop_emulator"))
from emulator.dialects import DIALECTS
from emulator.world import ShopWorld

world = ShopWorld(1)
data = world.initial_load()
dialect = DIALECTS[0]
url = "http://127.0.0.1:" + os.environ["INGEST_PUBLISH_PORT"]
headers = dialect.headers(os.environ["TOKEN_TEMPLATE"].format(shop_id=1))


def send(kind, values):
    response = httpx.post(url + "/api/v1/ingest/" + kind, headers=headers,
                          json=dialect.wrap(kind, 1, values), timeout=30)
    assert response.raise_for_status().json()["accepted"] == len(values)


if __name__ == "__main__":
    for kind in ("shops", "clients", "sellers", "products"):
        send(kind, [getattr(dialect, kind[:-1])(row) for row in data[kind]])
    events = []
    for i in range(100):
        order = world._new_order(world.rnd)
        for item in order.items:
            item["discount"] = 0
        order.total_amount = round(sum(item["price"] * item["qty"] for item in order.items), 2)
        order.order_id = str(uuid.uuid4())
        events.append(dialect.order_event(world._event("order_paid", order, datetime.now(timezone.utc), world.rnd)))
    import json
    from decimal import Decimal
    total = sum(Decimal(str(e["total_amount"])) for e in events)
    start = time.monotonic()
    send("orders", events)
    send("orders", events)
    Path("reports/orders.json").write_text(json.dumps({"orders": len(events), "revenue": str(total),
        "submitted": 2 * len(events), "seconds": time.monotonic() - start}))
