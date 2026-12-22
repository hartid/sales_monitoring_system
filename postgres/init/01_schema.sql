-- Оперативная БД (PostgreSQL): справочники магазинов, клиентов, продавцов, токены.
-- ingested_at - серверное время записи; по нему Airflow делает инкрементальную выгрузку.

CREATE TABLE IF NOT EXISTS shops (
    shop_id         integer       PRIMARY KEY,
    name            text          NOT NULL,
    commission_rate numeric(5,4)  NOT NULL CHECK (commission_rate >= 0 AND commission_rate <= 1),
    currency        char(3)       NOT NULL DEFAULT 'RUB',
    created_at      timestamptz   NOT NULL DEFAULT now(),
    updated_at      timestamptz   NOT NULL,
    ingested_at     timestamptz   NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS clients (
    shop_id     integer      NOT NULL,
    client_id   bigint       NOT NULL,
    full_name   text         NOT NULL,
    email       text,
    city        text,
    segment     text,
    created_at  timestamptz  NOT NULL DEFAULT now(),
    updated_at  timestamptz  NOT NULL,
    ingested_at timestamptz  NOT NULL DEFAULT now(),
    PRIMARY KEY (shop_id, client_id)
);
CREATE INDEX IF NOT EXISTS clients_ingested_idx ON clients (ingested_at);

CREATE TABLE IF NOT EXISTS sellers (
    shop_id     integer      NOT NULL,
    seller_id   bigint       NOT NULL,
    full_name   text         NOT NULL,
    region      text,
    hired_at    date,
    updated_at  timestamptz  NOT NULL,
    ingested_at timestamptz  NOT NULL DEFAULT now(),
    PRIMARY KEY (shop_id, seller_id)
);
CREATE INDEX IF NOT EXISTS sellers_ingested_idx ON sellers (ingested_at);
CREATE INDEX IF NOT EXISTS shops_ingested_idx ON shops (ingested_at);

CREATE TABLE IF NOT EXISTS users (
    user_id       serial PRIMARY KEY,
    login         text UNIQUE NOT NULL,
    password_hash text NOT NULL,
    role          text NOT NULL CHECK (role IN ('admin','analyst','shop_owner','tech')),
    shop_id       integer,
    is_active     boolean NOT NULL DEFAULT true
);

CREATE TABLE IF NOT EXISTS api_tokens (
    token_id   serial PRIMARY KEY,
    token_hash text UNIQUE NOT NULL,
    shop_id    integer NOT NULL,
    scopes     text[]  NOT NULL,
    expires_at timestamptz,
    revoked    boolean NOT NULL DEFAULT false
);
