"""portal-api на реальном PostgreSQL (TEST_PG_DSN), заглушки: SMTP и ClickHouse.

Пример запуска:  TEST_PG_DSN=postgresql://user:pass@127.0.0.1:5432/sales_test python -m pytest tests/test_portal_api.py
Без TEST_PG_DSN модуль пропускается.
"""
import hashlib
import importlib.util
import os
import re
import sys

import pytest

if not os.environ.get("TEST_PG_DSN"):
    pytest.skip("TEST_PG_DSN is not set", allow_module_level=True)
os.environ["PG_DSN"] = os.environ["TEST_PG_DSN"]

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_pkg = os.path.join(ROOT, "portal_api", "app")
_spec = importlib.util.spec_from_file_location("portal_app", os.path.join(_pkg, "__init__.py"), submodule_search_locations=[_pkg])
_mod = importlib.util.module_from_spec(_spec)
sys.modules["portal_app"] = _mod
_spec.loader.exec_module(_mod)

from fastapi.testclient import TestClient  # noqa: E402
from portal_app import config, mailer  # noqa: E402
from portal_app.db import migrate_and_seed  # noqa: E402
from portal_app.main import app  # noqa: E402
from portal_app.routers import analytics  # noqa: E402

PW = "Passw0rd-test"


class FakeCH:
    def __init__(self): self.calls = []
    def query(self, sql, parameters=None):
        self.calls.append((sql, parameters))
        rows = [{"revenue": 100.0, "cost": 40.0, "commission": 10.0, "profit": 50.0}] if "AS commission" in sql and "mart_daily_product" in sql \
            else [{"day": "2026-01-02", "revenue": 100, "cost": 40, "profit": 50}] if "GROUP BY day" in sql \
            else [{"orders": 2, "paid_revenue": 100.0}] if "mart_daily_shop" in sql and "AS orders" in sql and "GROUP BY" not in sql else []
        return type("R", (), {"named_results": lambda self_: iter(rows)})()


@pytest.fixture()
def env(monkeypatch):
    mails, ch = [], FakeCH()
    monkeypatch.setattr(mailer, "_send", lambda msg: mails.append(msg))
    monkeypatch.setattr(analytics, "ch_client", lambda request: ch)
    with TestClient(app) as client:
        with app.state.pg.connection() as conn:
            conn.execute("TRUNCATE portal_shops, portal_users, portal_audit, api_tokens RESTART IDENTITY CASCADE")
            conn.execute(f"ALTER SEQUENCE portal_shop_id_seq RESTART WITH {int(config.SHOP_ID_START)}")
        migrate_and_seed(app.state.pg)
        yield client, mails, ch


def login(c, email, password=PW):
    r = c.post("/api/auth/login", json={"email": email, "password": password})
    return r


def H(tok): return {"Authorization": f"Bearer {tok}"}


def admin_tok(c): return login(c, config.DEFAULT_ADMIN_EMAIL, config.DEFAULT_ADMIN_PASSWORD).json()["access_token"]


def make_user(c, admin, email, role, approve=True):
    r = c.post("/api/auth/register", json={"email": email, "password": PW, "role": role, "justification": "Нужен доступ для работы"})
    assert r.status_code == 202, r.text
    uid = next(u["id"] for u in c.get("/api/admin/users", headers=H(admin)).json() if u["email"] == email)
    if approve:
        assert c.post(f"/api/admin/users/{uid}/approve", headers=H(admin)).status_code == 200
        return uid, login(c, email).json()["access_token"]
    return uid, None


def body(msg): return msg.get_body(preferencelist=("plain",)).get_content()


# ------------------------------------------------------------------------------ регистрация и вход
def test_default_admin_and_tech_can_login(env):
    c, _, _ = env
    for email, pw, role in ((config.DEFAULT_ADMIN_EMAIL, config.DEFAULT_ADMIN_PASSWORD, "admin"),
                            (config.DEFAULT_TECH_EMAIL, config.DEFAULT_TECH_PASSWORD, "tech")):
        r = login(c, email, pw)
        assert r.status_code == 200 and r.json()["user"]["role"] == role
        assert c.get("/api/auth/me", headers=H(r.json()["access_token"])).json()["email"] == email
    assert login(c, config.DEFAULT_ADMIN_EMAIL.upper(), config.DEFAULT_ADMIN_PASSWORD).status_code == 200  # без учёта регистра
    assert c.get("/api/auth/me", headers=H(login(c, config.DEFAULT_ADMIN_EMAIL, config.DEFAULT_ADMIN_PASSWORD).json()["access_token"])).json()["menu"] == \
        ["users", "shops", "dashboards", "tech_dashboards"]


def test_registration_request_goes_to_admin_and_requires_approval(env):
    c, mails, _ = env
    r = c.post("/api/auth/register", json={"email": "Anna@Example.com", "password": PW, "role": "analyst", "justification": "Анализ продаж сети"})
    assert r.status_code == 202
    assert mails and mails[-1]["To"] == config.ADMIN_NOTIFY_EMAIL and "анна" not in body(mails[-1]).lower()
    assert "anna@example.com" in body(mails[-1]) and "analyst" in body(mails[-1])
    # до одобрения: пароль верный, но доступа нет
    r = login(c, "anna@example.com")
    assert r.status_code == 403 and "рассматривается" in r.json()["detail"]
    assert login(c, "anna@example.com", "wrong-Pass1").status_code == 401
    assert c.post("/api/auth/register", json={"email": "anna@example.com", "password": PW, "role": "analyst", "justification": "повторно подаю"}).status_code == 409


@pytest.mark.parametrize("payload", [
    {"email": "x@example.com", "password": "short1", "role": "analyst", "justification": "достаточно длинное"},
    {"email": "x@example.com", "password": "onlyletters", "role": "analyst", "justification": "достаточно длинное"},
    {"email": "x@example.com", "password": PW, "role": "admin", "justification": "достаточно длинное"},
    {"email": "x@example.com", "password": PW, "role": "tech", "justification": "достаточно длинное"},
    {"email": "not-an-email", "password": PW, "role": "analyst", "justification": "достаточно длинное"},
    {"email": "x@example.com", "password": PW, "role": "analyst", "justification": "коротко"}])
def test_registration_validation(env, payload):
    assert env[0].post("/api/auth/register", json=payload).status_code == 422


def test_admin_approve_reject_and_reapply(env):
    c, mails, _ = env
    adm = admin_tok(c)
    uid, tok = make_user(c, adm, "ok@example.com", "analyst")
    assert tok and "заявка одобрена" in mails[-1]["Subject"] and mails[-1]["To"] == "ok@example.com"
    assert c.get("/api/auth/me", headers=H(tok)).json()["role"] == "analyst"

    rid, _ = make_user(c, adm, "no@example.com", "shop_owner", approve=False)
    r = c.post(f"/api/admin/users/{rid}/reject", headers=H(adm), json={"reason": "Недостаточно данных"})
    assert r.status_code == 200 and "отказано" in mails[-1]["Subject"] and "Недостаточно данных" in body(mails[-1])
    assert login(c, "no@example.com").status_code == 403
    # повторная заявка после отказа
    assert c.post("/api/auth/register", json={"email": "no@example.com", "password": PW, "role": "analyst", "justification": "Подаю заново"}).status_code == 202
    assert c.get(f"/api/admin/users/{rid}", headers=H(adm)).json()["status"] == "pending"
    assert c.post(f"/api/admin/users/{rid}/approve", headers=H(adm), json={"role": "shop_owner"}).json()["role"] == "shop_owner"


def test_user_list_puts_new_requests_first_and_filters(env):
    c, _, _ = env
    adm = admin_tok(c)
    make_user(c, adm, "a@example.com", "analyst")
    make_user(c, adm, "p@example.com", "shop_owner", approve=False)
    users = c.get("/api/admin/users", headers=H(adm)).json()
    assert users[0]["status"] == "pending" and users[0]["email"] == "p@example.com"
    assert {u["email"] for u in c.get("/api/admin/users?status=active", headers=H(adm)).json()} >= {"a@example.com", config.DEFAULT_ADMIN_EMAIL}
    assert c.get("/api/admin/summary", headers=H(adm)).json()["users"]["pending"] == 1


def test_revoke_takes_effect_immediately(env):
    c, mails, _ = env
    adm = admin_tok(c)
    uid, tok = make_user(c, adm, "r@example.com", "analyst")
    assert c.get("/api/dashboards", headers=H(tok)).status_code == 200
    assert c.post(f"/api/admin/users/{uid}/revoke", headers=H(adm), json={"reason": "Нарушение"}).status_code == 200
    assert "доступ отозван" in mails[-1]["Subject"]
    assert c.get("/api/dashboards", headers=H(tok)).status_code == 401           # выданный JWT перестал работать
    assert login(c, "r@example.com").status_code == 403
    me = c.get("/api/admin/users?role=admin", headers=H(adm)).json()[0]["id"]
    assert c.post(f"/api/admin/users/{me}/revoke", headers=H(adm)).status_code == 400  # себя нельзя


def test_brute_force_lock(env):
    c, _, _ = env
    for _ in range(config.LOGIN_MAX_ATTEMPTS):
        assert login(c, config.DEFAULT_TECH_EMAIL, "bad-Pass123").status_code == 401
    assert login(c, config.DEFAULT_TECH_EMAIL, config.DEFAULT_TECH_PASSWORD).status_code == 429  # даже верный пароль


def test_jwt_validation_refresh_and_password_change(env):
    c, _, _ = env
    r = login(c, config.DEFAULT_ADMIN_EMAIL, config.DEFAULT_ADMIN_PASSWORD).json()
    assert c.get("/api/auth/me").status_code == 401
    assert c.get("/api/auth/me", headers=H("garbage")).status_code == 401
    assert c.get("/api/auth/me", headers=H(r["refresh_token"])).status_code == 401      # refresh не годится как access
    assert c.post("/api/auth/refresh", json={"refresh_token": r["access_token"]}).status_code == 401
    new = c.post("/api/auth/refresh", json={"refresh_token": r["refresh_token"]}).json()
    assert c.get("/api/auth/me", headers=H(new["access_token"])).status_code == 200
    assert c.post("/api/auth/change-password", headers=H(r["access_token"]),
                  json={"old_password": "wrong", "new_password": "New-Pass123"}).status_code == 400
    assert c.post("/api/auth/change-password", headers=H(r["access_token"]),
                  json={"old_password": config.DEFAULT_ADMIN_PASSWORD, "new_password": "New-Pass123"}).status_code == 200
    assert login(c, config.DEFAULT_ADMIN_EMAIL, config.DEFAULT_ADMIN_PASSWORD).status_code == 401
    assert login(c, config.DEFAULT_ADMIN_EMAIL, "New-Pass123").status_code == 200


# -------------------------------------------------------------------------------------------- роли
def test_role_based_access(env):
    c, _, _ = env
    adm = admin_tok(c)
    _, analyst = make_user(c, adm, "an@example.com", "analyst")
    _, owner = make_user(c, adm, "ow@example.com", "shop_owner")
    tech = login(c, config.DEFAULT_TECH_EMAIL, config.DEFAULT_TECH_PASSWORD).json()["access_token"]
    for tok in (analyst, owner, tech):
        assert c.get("/api/admin/users", headers=H(tok)).status_code == 403
        assert c.get("/api/admin/shops", headers=H(tok)).status_code == 403
    assert c.post("/api/shops", headers=H(analyst), json={"name": "Мой магазин"}).status_code == 403   # кнопка только у shop_owner
    assert c.post("/api/shops", headers=H(tech), json={"name": "Мой магазин"}).status_code == 403
    assert c.get("/api/analytics/overview", headers=H(tech)).status_code == 403                       # tech не видит бизнес-данные
    assert c.get("/api/admin/users").status_code == 401


def test_dashboards_per_role(env):
    c, _, _ = env
    adm = admin_tok(c)
    _, analyst = make_user(c, adm, "an@example.com", "analyst")
    _, owner = make_user(c, adm, "ow@example.com", "shop_owner")
    tech = login(c, config.DEFAULT_TECH_EMAIL, config.DEFAULT_TECH_PASSWORD).json()["access_token"]
    keys = lambda tok, q="": {d["key"]: d for d in c.get("/api/dashboards" + q, headers=H(tok)).json()}  # noqa: E731
    assert set(keys(adm)) == {"sales-overview", "sellers", "system-health"}
    assert set(keys(adm, "?kind=tech")) == {"system-health"}
    assert set(keys(analyst)) == {"sales-overview", "sellers"} and "grafana_url" in keys(analyst)["sales-overview"]
    assert set(keys(tech)) == {"system-health"}
    o = keys(owner)
    assert set(o) == {"sales-overview", "sellers"} and all("grafana_url" not in d and d["scope"] == "own_shops" for d in o.values())
    assert c.get("/api/dashboards/system-health", headers=H(analyst)).status_code == 403
    assert c.get("/api/dashboards/system-health", headers=H(tech)).status_code == 200


# ------------------------------------------------------------------------------------------ магазины
def api_key_from(msg):
    return re.search(r"API_key: (smk_\S+)", body(msg)).group(1)


def token_row(c, key):
    with app.state.pg.connection() as conn:
        return conn.execute("SELECT * FROM api_tokens WHERE token_hash = %s", (hashlib.sha256(key.encode()).hexdigest(),)).fetchone()


def test_shop_registration_approval_key_revoke_and_rotate(env):
    c, mails, _ = env
    adm = admin_tok(c)
    _, owner = make_user(c, adm, "ow@example.com", "shop_owner")
    r = c.post("/api/shops", headers=H(owner), json={"name": "Техномир", "description": "Электроника онлайн"})
    assert r.status_code == 201 and r.json()["status"] == "pending" and r.json()["shop_id"] is None
    pk = r.json()["id"]
    assert "новая заявка на регистрацию магазина" in mails[-1]["Subject"] and "Техномир" in body(mails[-1])
    assert c.post("/api/shops", headers=H(owner), json={"name": "техномир"}).status_code == 409

    assert c.get("/api/admin/shops?status=pending", headers=H(adm)).json()[0]["owner_email"] == "ow@example.com"
    ok = c.post(f"/api/admin/shops/{pk}/approve", headers=H(adm))
    assert ok.status_code == 200 and ok.json()["shop_id"] == config.SHOP_ID_START
    mail = mails[-1]
    assert mail["To"] == "ow@example.com" and "API_key" in body(mail)
    key = api_key_from(mail)
    row = token_row(c, key)                                   # в БД только хеш; доступ как у ingest-api
    assert row and row["shop_id"] == config.SHOP_ID_START and not row["revoked"] and "ingest:orders" in row["scopes"]
    assert c.get("/api/shops", headers=H(owner)).json()[0]["status"] == "active"

    # перевыпуск ключа: старый отзывается, новый приходит на почту
    assert c.post(f"/api/shops/{pk}/rotate-key", headers=H(owner)).status_code == 200
    key2 = api_key_from(mails[-1])
    assert key2 != key and token_row(c, key)["revoked"] and not token_row(c, key2)["revoked"]

    # отзыв магазина админом
    assert c.post(f"/api/admin/shops/{pk}/revoke", headers=H(adm), json={"reason": "Нарушение правил"}).status_code == 200
    assert token_row(c, key2)["revoked"] and "доступ магазина отозван" in mails[-1]["Subject"]
    assert c.post(f"/api/shops/{pk}/rotate-key", headers=H(owner)).status_code == 409


def test_shop_reject_and_owner_isolation(env):
    c, mails, _ = env
    adm = admin_tok(c)
    _, o1 = make_user(c, adm, "o1@example.com", "shop_owner")
    _, o2 = make_user(c, adm, "o2@example.com", "shop_owner")
    pk = c.post("/api/shops", headers=H(o1), json={"name": "Магазин-1"}).json()["id"]
    assert c.get(f"/api/shops/{pk}", headers=H(o2)).status_code == 404            # чужой магазин не виден
    assert c.get("/api/shops", headers=H(o2)).json() == []
    assert c.post(f"/api/admin/shops/{pk}/reject", headers=H(adm), json={"reason": "Нет документов"}).status_code == 200
    assert "в регистрации магазина отказано" in mails[-1]["Subject"] and mails[-1]["To"] == "o1@example.com"
    assert c.post(f"/api/admin/shops/{pk}/approve", headers=H(adm)).status_code == 200  # можно пересмотреть


def test_approval_is_rolled_back_when_key_email_fails(env, monkeypatch):
    c, mails, _ = env
    adm = admin_tok(c)
    _, owner = make_user(c, adm, "ow@example.com", "shop_owner")
    pk = c.post("/api/shops", headers=H(owner), json={"name": "Магазин"}).json()["id"]
    def boom(msg): raise ConnectionRefusedError("smtp down")
    monkeypatch.setattr(mailer, "_send", boom)
    r = c.post(f"/api/admin/shops/{pk}/approve", headers=H(adm))
    assert r.status_code == 502
    assert c.get(f"/api/admin/shops/{pk}", headers=H(adm)).json()["status"] == "pending"   # ключ не потерян: решение откатено
    with app.state.pg.connection() as conn:
        assert conn.execute("SELECT count(*) AS n FROM api_tokens").fetchone()["n"] == 0
    monkeypatch.setattr(mailer, "_send", lambda m: mails.append(m))
    assert c.post(f"/api/admin/shops/{pk}/approve", headers=H(adm)).status_code == 200


# --------------------------------------------------------------------------------------- аналитика
def test_analytics_scoping_by_role(env):
    c, _, ch = env
    adm = admin_tok(c)
    _, analyst = make_user(c, adm, "an@example.com", "analyst")
    _, owner = make_user(c, adm, "ow@example.com", "shop_owner")

    # shop_owner без магазинов: пусто, ClickHouse не опрашивается
    r = c.get("/api/analytics/overview", headers=H(owner))
    assert r.status_code == 200 and r.json()["kpis"] is None and ch.calls == []

    pk = c.post("/api/shops", headers=H(owner), json={"name": "Мой"}).json()["id"]
    c.post(f"/api/admin/shops/{pk}/approve", headers=H(adm))
    sid = config.SHOP_ID_START
    r = c.get("/api/analytics/overview", headers=H(owner))
    assert r.status_code == 200 and r.json()["kpis"]["avg_check"] == 50.0 and r.json()["shop_ids"] == [sid]
    assert all(p["shops"] == [sid] for _, p in ch.calls)                         # фильтр по магазинам применён на сервере
    assert c.get(f"/api/analytics/overview?shop_ids={sid}&shop_ids=1", headers=H(owner)).status_code == 403   # чужой магазин
    assert c.get(f"/api/analytics/shops?shop_ids=1", headers=H(owner)).status_code == 403

    ch.calls.clear()
    assert c.get("/api/analytics/overview", headers=H(analyst)).status_code == 200
    assert all("shops" not in p for _, p in ch.calls)                             # analyst: все магазины
    assert c.get("/api/analytics/sellers?shop_ids=1&shop_ids=2", headers=H(adm)).json()["shop_ids"] == [1, 2]
    assert c.get("/api/analytics/overview?date_from=2026-02-01&date_to=2026-01-01", headers=H(adm)).status_code == 422
    assert c.get("/api/analytics/overview?date_from=2024-01-01&date_to=2026-01-01", headers=H(adm)).status_code == 422


# --------------------------------------------------- SQL аналитики на настоящем движке ClickHouse (chdb)
def test_analytics_sql_on_clickhouse_engine_with_owner_isolation(env, monkeypatch, tmp_path):
    chdb = pytest.importorskip("chdb")
    import json
    import tempfile
    from datetime import date, datetime, timedelta, timezone
    from chdb import session

    sess = session.Session(tempfile.mkdtemp())

    def statements(path):
        txt = re.sub(r"--.*", "", open(os.path.join(ROOT, path)).read())
        return [x.strip() for x in txt.split(";") if x.strip()]

    for st in statements("clickhouse/init/01_schema.sql"):
        sess.query(st)
    sess.query("USE sales")
    for st in statements("clickhouse/init/02_marts.sql"):  # витрины как обычные таблицы
        m = re.match(r"CREATE MATERIALIZED VIEW IF NOT EXISTS sales\.(\w+)\s+REFRESH EVERY 30 SECOND\s+ENGINE = MergeTree ORDER BY \(.*?\)\s+AS\s+(SELECT.*)", st, re.S)
        if m:
            marts = globals().setdefault("_marts", {})
            marts[m.group(1)] = m.group(2)

    sid1, sid2 = config.SHOP_ID_START, config.SHOP_ID_START + 1
    for sid, name in ((sid1, "Мой магазин"), (sid2, "Чужой магазин")):
        sess.query(f"INSERT INTO sales.dim_shop VALUES ({sid}, '{name}', 0.1, 'RUB', now64(3), now64(3))")
        sess.query(f"INSERT INTO sales.dim_product VALUES ({sid}, 'p-1', 'Phone', 'Электроника', 'Смартфоны', 'Aurora', 'шт', 599, 300, 'RUB', now64(3))")
        sess.query(f"INSERT INTO sales.dim_client VALUES ({sid}, 5, 'Иван', 'a@b.c', 'Москва', 'vip', now64(3))")
        sess.query(f"INSERT INTO sales.dim_seller VALUES ({sid}, 7, 'Пётр', 'Центр', NULL, now64(3))")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    def fact(sid, oid, status, sign):
        k = sign
        return (f"('{oid}',1,generateUUIDv4(),{sid},'{now}',5,7,'p-1',{2 * k},599,0.1,{1078.2 * k},{600 * k},{107.82 * k},"
                f"{370.38 * k},'{status}','card',now64(3))")
    rows = [fact(sid1, "o1", "paid", 1), fact(sid1, "o1", "returned", -1), fact(sid1, "o2", "paid", 1), fact(sid2, "o3", "paid", 1)]
    sess.query("INSERT INTO sales.fact_sales VALUES " + ",".join(rows))
    for name, sel in globals()["_marts"].items():
        sess.query(f"CREATE TABLE sales.{name} ENGINE = MergeTree ORDER BY tuple() AS " + sel)

    def lit(v, typ):
        if typ.startswith("Array"):
            return "[" + ",".join(lit(x, typ[6:-1]) for x in v) + "]"
        if typ == "Date":
            return f"'{v.isoformat()}'"
        if typ == "String":
            return "'" + str(v).replace("'", "\\'") + "'"
        return str(int(v))

    class ChdbClient:
        def query(self, sql, parameters=None):
            sql = re.sub(r"\{(\w+):([\w()]+)\}", lambda m: lit(parameters[m.group(1)], m.group(2)), sql)
            out = str(sess.query(sql, "JSONEachRow")).strip()
            rows_ = [json.loads(line) for line in out.splitlines() if line]
            return type("R", (), {"named_results": lambda self_: iter(rows_)})()

    monkeypatch.setattr(analytics, "ch_client", lambda request: ChdbClient())
    c, _, _ = env
    adm = admin_tok(c)
    _, owner = make_user(c, adm, "ow@example.com", "shop_owner")
    pk = c.post("/api/shops", headers=H(owner), json={"name": "Мой магазин"}).json()["id"]
    c.post(f"/api/admin/shops/{pk}/approve", headers=H(adm))      # владелец получает shop_id == SHOP_ID_START
    today = date.today()
    q = f"date_from={today - timedelta(days=1)}&date_to={today + timedelta(days=1)}"

    admin_all = c.get(f"/api/analytics/overview?{q}", headers=H(adm)).json()
    mine = c.get(f"/api/analytics/overview?{q}", headers=H(owner)).json()
    assert round(admin_all["kpis"]["revenue"], 2) == 2156.4 and admin_all["kpis"]["orders"] == 3   # o1 вернули (0) + o2 + o3
    assert round(mine["kpis"]["revenue"], 2) == 1078.2 and mine["kpis"]["orders"] == 2             # только свой магазин
    assert mine["kpis"]["avg_check"] == 1078.2 and len(mine["daily"]) == 1
    for ep in ("top-products", "categories", "brands", "shops", "segments", "sellers"):
        a = c.get(f"/api/analytics/{ep}?{q}", headers=H(adm)).json()["items"]
        o = c.get(f"/api/analytics/{ep}?{q}", headers=H(owner)).json()["items"]
        assert a and o, ep
        if ep in ("shops",):
            assert {x["shop_id"] for x in a} == {sid1, sid2} and {x["shop_id"] for x in o} == {sid1}
            assert o[0]["name"] == "Мой магазин"
    top = c.get(f"/api/analytics/top-products?{q}&limit=5&brand=Aurora", headers=H(owner)).json()["items"]
    assert top[0]["product_id"] == "p-1" and top[0]["brand"] == "Aurora" and top[0]["units"] == 2
    assert c.get(f"/api/analytics/top-products?{q}&brand=Nope", headers=H(owner)).json()["items"] == []

def test_dashboard_snapshot_permissions(env, monkeypatch):
    from portal_app.routers import render
    monkeypatch.setattr(render, "snapshot", lambda uid: uid)
    c, _, _ = env
    admin = admin_tok(c)
    tech = login(c, config.DEFAULT_TECH_EMAIL, config.DEFAULT_TECH_PASSWORD).json()["access_token"]
    _, owner = make_user(c, admin, "owner@example.com", "shop_owner")
    _, analyst = make_user(c, admin, "analyst@example.com", "analyst")
    for board in ["sales-overview", "sellers", "system-health"]:
        path = f"/api/dashboards/{board}/snapshot"
        assert c.get(path).status_code == 401
        for token in [owner, analyst, tech, admin]:
            allowed = token in (admin, tech if board == "system-health" else analyst)
            assert c.get(path, headers=H(token)).status_code == (200 if allowed else 403)
