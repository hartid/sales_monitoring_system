"""One-shot setup. Only this container and Grafana receive admin credentials."""
import os
import time

import httpx

base = os.environ["INTERNAL_GRAFANA"]
login = "portal-render"
password = os.environ["VIEWER_PASSWORD"]
with httpx.Client(base_url=base, auth=(os.environ["ADMIN_USER"], os.environ["ADMIN_PASSWORD"])) as api:
    for _ in range(90):
        try:
            if api.get("/api/health").is_success:
                break
        except httpx.TransportError:
            pass
        time.sleep(2)
    user = api.get("/api/users/lookup", params={"loginOrEmail": login})
    if user.status_code == 404:
        api.post("/api/admin/users", json={"name": "Portal snapshots", "login": login,
                 "email": "portal-render@example.invalid", "password": password}).raise_for_status()
        user = api.get("/api/users/lookup", params={"loginOrEmail": login})
    info = user.raise_for_status().json()
    if info["login"] != login or info["isGrafanaAdmin"] or info["email"] != "portal-render@example.invalid":
        raise RuntimeError("Reserved Grafana login is occupied")
    uid = info["id"]
    api.patch(f"/api/org/users/{uid}", json={"role": "Viewer"}).raise_for_status()
    if api.get("/api/user", auth=(login, password)).status_code == 401:
        api.put(f"/api/admin/users/{uid}/password", json={"password": password}).raise_for_status()
    roles = api.get("/api/user/orgs", auth=(login, password)).raise_for_status().json()
    if not roles or any(r["role"] != "Viewer" for r in roles):
        raise RuntimeError("Unexpected renderer role")
    print("Verified Grafana Viewer")
