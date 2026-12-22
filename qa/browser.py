import os
from uuid import uuid4
from playwright.sync_api import sync_playwright, expect


def exercise(url, email, password):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("BROWSER_CHANNEL") or None)
        page = browser.new_page()
        page.set_default_timeout(10000)
        page.on("dialog", lambda d: d.accept())
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        def click(text):
            page.get_by_role("button", name=text, exact=True).click()

        def fill(name, value):
            page.locator(f'[name="{name}"]').fill(value)

        def login(user, pw):
            fill("email", user)
            fill("password", pw)
            click("Войти")
            expect(page.locator("aside")).to_be_visible()

        page.goto(url)
        owner = uuid4().hex + "@example.com"
        click("Запросить доступ")
        fill("email", owner)
        fill("password", "Sales2026Test")
        fill("justification", "Проверка доступа магазина")
        click("Отправить заявку")
        expect(page.locator("#login")).to_be_visible()
        login(email, password)
        expect(page.locator(".cards")).to_contain_text("Выручка")
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        page.set_viewport_size({"width": 1280, "height": 900})
        assert page.pdf(format="A4").startswith(b"%PDF")
        fill("brand", "QA")
        click("Применить")
        expect(page.locator("#results")).to_contain_text("Бренд · QA")
        expect(page.locator(".cards")).not_to_contain_text("Средний чек")
        click("Сбросить фильтры")
        expect(page.locator(".cards")).to_contain_text("Средний чек")
        with page.expect_download() as downloaded:
            click("Скачать CSV")
        csv_text = downloaded.value.path().read_text(encoding="utf-8-sig")
        assert "Выручка" in csv_text
        if not os.getenv("TEST_PG_DSN") and os.getenv("QA_VERIFY_ORDERS"):
            import csv
            import json
            from pathlib import Path
            from decimal import Decimal
            expected = json.loads(Path("reports/orders.json").read_text())
            rows = csv.DictReader(csv_text.splitlines(), delimiter=";")
            assert sum(Decimal(row["Выручка"]) for row in rows) == Decimal(expected["revenue"])
        for title in ["Товары", "Категории", "Бренды", "Магазины", "Сегменты", "Продавцы"]:
            click(title)
            expect(page.locator("#results section")).to_be_visible()
        click("Пользователи")
        card = page.locator("article").filter(has_text=owner)
        card.get_by_text("Одобрить").click()
        expect(card).to_contain_text("Активен")
        click("Выйти")
        login(owner, "Sales2026Test")
        expect(page.locator("aside")).not_to_contain_text("Пользователи")
        click("Мои магазины")
        fill("name", "Магазин QA")
        click("Подать заявку")
        expect(page.locator("article")).to_contain_text("На рассмотрении")
        click("Выйти")
        login(email, password)
        click("Заявки магазинов")
        shop = page.locator("article").filter(has_text=owner)
        shop.get_by_text("Одобрить").click()
        expect(shop).to_contain_text("Активен")
        click("Выйти")
        login(owner, "Sales2026Test")
        expect(page.locator(".cards")).to_contain_text("Выручка")
        expect(page.get_by_text("Grafana · 7 дней")).to_have_count(0)
        click("Мои магазины")
        click("Перевыпустить ключ")
        expect(page.get_by_role("status")).to_contain_text("отправлен")
        click("Профиль")
        fill("old_password", "Sales2026Test")
        fill("new_password", "Sales2026Changed")
        click("Сменить пароль")
        expect(page.locator("#login")).to_be_visible()
        login(owner, "Sales2026Changed")
        click("Выйти")
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    exercise(os.environ["QA_URL"], os.environ["DEFAULT_ADMIN_EMAIL"], os.environ["DEFAULT_ADMIN_PASSWORD"])
