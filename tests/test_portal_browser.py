import os
import threading
import time
import socket

import pytest

if not os.getenv("TEST_PG_DSN"):
    pytest.skip("Requires isolated PostgreSQL", allow_module_level=True)

pytest.importorskip("playwright")
import uvicorn
from test_portal_api import app, config, env
from qa.browser import exercise
from qa.load import measure
from test_portal_api import admin_tok


@pytest.fixture
def live_url(env):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="warning"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(.05)
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            thread.join(5)


def test_browser(env, live_url):
    exercise(live_url, config.DEFAULT_ADMIN_EMAIL, config.DEFAULT_ADMIN_PASSWORD)
    if os.getenv("RUN_LOAD") == "1":
        measure(live_url, admin_tok(env[0]))


def test_owner_reports(env, live_url, monkeypatch):
    from io import BytesIO
    from playwright.sync_api import sync_playwright, expect
    from pypdf import PdfReader
    from test_portal_api import H, PW, make_user

    client, _, ch = env
    admin = admin_tok(client)
    accounts = {}
    for name in ("NorthStore", "SouthStore"):
        email = name.lower() + "@example.com"
        _, token = make_user(client, admin, email, "shop_owner")
        pk = client.post("/api/shops", headers=H(token), json={"name": name}).json()["id"]
        approved = client.post(f"/api/admin/shops/{pk}/approve", headers=H(admin)).json()
        accounts[approved["shop_id"]] = (email, name)

    original = ch.query

    def query(sql, parameters):
        if "GROUP BY m.shop_id" not in sql:
            return original(sql, parameters)
        rows = [{"shop_id": sid, "name": accounts[sid][1], "revenue": 123}
                for sid in parameters.get("shops", accounts)]
        return type("Response", (), {"named_results": lambda self: iter(rows)})()

    monkeypatch.setattr(ch, "query", query)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("BROWSER_CHANNEL") or None)
        for sid, (email, name) in accounts.items():
            foreign = next(other for other in accounts if other != sid)
            page = browser.new_page()
            page.goto(live_url)
            page.fill('[name=email]', email)
            page.fill('[name=password]', PW)
            page.get_by_text("Войти", exact=True).click()
            page.get_by_text("Магазины", exact=True).click()
            expect(page.locator("table")).to_contain_text(name)
            with page.expect_download() as download:
                page.get_by_text("Скачать CSV").click()
            csv = download.value.path().read_text(encoding="utf-8-sig")
            pdf = PdfReader(BytesIO(page.pdf(format="A4")))
            for content in [csv, page.locator("table").inner_text(), "".join(p.extract_text() for p in pdf.pages)]:
                assert name in content and accounts[foreign][1] not in content
            page.fill('[name=shop_ids]', str(foreign))
            page.get_by_text("Применить").click()
            expect(page.locator("#results")).to_contain_text("Нет доступа")
            expect(page.get_by_text("Скачать CSV")).to_have_count(0)
            page.close()
        browser.close()
