import hashlib
import secrets

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from . import config
from .security import hash_password

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS api_tokens (
    token_id   serial PRIMARY KEY,
    token_hash text UNIQUE NOT NULL,
    shop_id    integer NOT NULL,
    scopes     text[]  NOT NULL,
    expires_at timestamptz,
    revoked    boolean NOT NULL DEFAULT false
);

CREATE TABLE IF NOT EXISTS portal_users (
    user_id            bigserial PRIMARY KEY,
    email              text NOT NULL,
    password_hash      text NOT NULL,
    role               text CHECK (role IN ('admin', 'shop_owner', 'analyst', 'tech')),
    requested_role     text CHECK (requested_role IN ('shop_owner', 'analyst')),
    role_justification text,
    status             text NOT NULL CHECK (status IN ('pending', 'active', 'rejected', 'revoked')),
    failed_logins      integer NOT NULL DEFAULT 0,
    locked_until       timestamptz,
    created_at         timestamptz NOT NULL DEFAULT now(),
    decided_at         timestamptz,
    decided_by         bigint,
    decision_reason    text,
    last_login_at      timestamptz
);
CREATE UNIQUE INDEX IF NOT EXISTS portal_users_email_uq ON portal_users (lower(email));

CREATE SEQUENCE IF NOT EXISTS portal_shop_id_seq START {int(config.SHOP_ID_START)};

CREATE TABLE IF NOT EXISTS portal_shops (
    portal_shop_id bigserial PRIMARY KEY,
    owner_id       bigint NOT NULL REFERENCES portal_users (user_id),
    name           text NOT NULL,
    description    text,
    status         text NOT NULL CHECK (status IN ('pending', 'active', 'rejected', 'revoked')),
    shop_id        integer UNIQUE,
    token_id       integer,
    requested_at   timestamptz NOT NULL DEFAULT now(),
    decided_at     timestamptz,
    decided_by     bigint,
    decision_reason text
);
CREATE INDEX IF NOT EXISTS portal_shops_owner_idx ON portal_shops (owner_id);

CREATE TABLE IF NOT EXISTS portal_audit (
    id        bigserial PRIMARY KEY,
    at        timestamptz NOT NULL DEFAULT now(),
    actor_id  bigint,
    action    text NOT NULL,
    target    text,
    details   jsonb
);
"""


def make_pool() -> ConnectionPool:
    return ConnectionPool(config.PG_DSN, min_size=1, max_size=10, open=True, timeout=30,
                          kwargs={"row_factory": dict_row})


def migrate_and_seed(pool: ConnectionPool) -> None:
    """Идемпотентная миграция и создание учётных записей admin и tech по умолчанию (из .env)."""
    with pool.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(727001)")
        conn.execute(SCHEMA)
        for email, password, role in ((config.DEFAULT_ADMIN_EMAIL, config.DEFAULT_ADMIN_PASSWORD, "admin"),
                                      (config.DEFAULT_TECH_EMAIL, config.DEFAULT_TECH_PASSWORD, "tech")):
            exists = conn.execute("SELECT 1 FROM portal_users WHERE lower(email) = lower(%s)", (email,)).fetchone()
            if not exists:  # существующие записи (и их пароли) не трогаем
                conn.execute(
                    "INSERT INTO portal_users (email, password_hash, role, status, decided_at) "
                    "VALUES (%s, %s, %s, 'active', now())", (email, hash_password(password), role))


def audit(conn, actor_id: int | None, action: str, target: str, details: dict | None = None) -> None:
    from psycopg.types.json import Jsonb
    conn.execute("INSERT INTO portal_audit (actor_id, action, target, details) VALUES (%s, %s, %s, %s)",
                 (actor_id, action, target, Jsonb(details or {})))


def create_api_key(conn, shop_id: int) -> tuple[str, int]:
    """Новый API-ключ магазина: в БД только sha256, открытый ключ возвращается один раз."""
    plain = "smk_" + secrets.token_urlsafe(32)
    row = conn.execute(
        "INSERT INTO api_tokens (token_hash, shop_id, scopes) VALUES (%s, %s, ARRAY['ingest:master', 'ingest:orders']) "
        "RETURNING token_id", (hashlib.sha256(plain.encode()).hexdigest(), shop_id)).fetchone()
    return plain, row["token_id"]
