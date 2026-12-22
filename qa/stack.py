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
    measure(url, token)
