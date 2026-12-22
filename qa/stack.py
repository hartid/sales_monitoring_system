"""Isolated compose environment. Creates an approved owner and a pending shop."""
import os
import time

import httpx
from browser import exercise
from load import measure

url = os.getenv("QA_URL", "http://127.0.0.1:8100")
email = os.environ["DEFAULT_ADMIN_EMAIL"]
password = os.environ["DEFAULT_ADMIN_PASSWORD"]

with httpx.Client(base_url=url, timeout=60) as client:
    login = client.post("/api/auth/login", json={"email": email, "password": password})
    token = login.raise_for_status().json()["access_token"]
    client.headers["Authorization"] = "Bearer " + token
    import json
    from decimal import Decimal
    from pathlib import Path
    expected = json.loads(Path("reports/orders.json").read_text())
    for _ in range(90):
        data = client.get("/api/analytics/overview?shop_ids=1").raise_for_status().json()
        if data["kpis"]["orders"] == expected["orders"]:
            break
        time.sleep(4)
    assert data["kpis"]["orders"] == expected["orders"], data
    assert Decimal(str(data["kpis"]["revenue"])) == Decimal(expected["revenue"]), data
    print("Verified order count and revenue after duplicate delivery", data["kpis"])
    import subprocess
    with open("qa/grafana_check.py", "rb") as script:
        subprocess.run(["docker", "compose", "exec", "-T", "portal-api", "python", "-",
                        expected["revenue"], str(expected["orders"])], stdin=script, check=True)
    os.environ["QA_VERIFY_ORDERS"] = "1"
    exercise(url, email, password)
    boards = client.get("/api/dashboards").raise_for_status().json()
    assert len(boards) == 3
    for board in boards:
        for attempt in range(12):
            response = client.get(board["grafana_url"])
            if response.status_code != 503:
                break
            time.sleep(5)
        assert response.raise_for_status().content.startswith(b"\x89PNG")
    for section in ("overview", "shops", "segments", "sellers", "categories", "brands", "top-products"):
        client.get("/api/analytics/" + section).raise_for_status()
    measure(url, token, workers=20, iterations=50)

    result = json.loads(Path("load-result.json").read_text())
    summary = (
        "## Проверка Docker Compose\n\n"
        f"После {expected['submitted']} событий учтено {expected['orders']} заказов. "
        f"Выручка {expected['revenue']} сверена с CSV и запросом панели Grafana.\n\n"
        "| Потоки | Запросы | Ошибки | RPS | p50, мс | p95, мс | p99, мс |\n"
        "|---|---|---|---|---|---|---|\n"
        + "| " + " | ".join(str(result[k]) for k in
            ("workers", "requests", "errors", "rps", "p50_ms", "p95_ms", "p99_ms")) + " |\n"
    )
    Path("reports/compose.md").write_text(summary, encoding="utf-8")
    if os.getenv("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as file:
            file.write(summary)
