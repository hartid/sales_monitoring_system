-- Аналитическое хранилище: только измерения (dim_*), факт (fact_sales) и витрины (mart_*).
-- Сырые и необработанные данные сюда не попадают.

CREATE DATABASE IF NOT EXISTS sales;

CREATE TABLE IF NOT EXISTS sales.dim_shop
(
    shop_id         UInt32,
    name            String,
    commission_rate Decimal(5, 4),
    currency        LowCardinality(String),
    created_at      DateTime64(3, 'UTC'),
    updated_at      DateTime64(3, 'UTC')
)
ENGINE = ReplacingMergeTree(updated_at)
ORDER BY shop_id;

CREATE TABLE IF NOT EXISTS sales.dim_client
(
    shop_id    UInt32,
    client_id  UInt64,
    full_name  String,
    email      String,
    city       String,
    segment    LowCardinality(String),
    updated_at DateTime64(3, 'UTC')
)
ENGINE = ReplacingMergeTree(updated_at)
ORDER BY (shop_id, client_id);

CREATE TABLE IF NOT EXISTS sales.dim_seller
(
    shop_id    UInt32,
    seller_id  UInt64,
    full_name  String,
    region     LowCardinality(String),
    hired_at   Nullable(Date),
    updated_at DateTime64(3, 'UTC')
)
ENGINE = ReplacingMergeTree(updated_at)
ORDER BY (shop_id, seller_id);

CREATE TABLE IF NOT EXISTS sales.dim_product
(
    shop_id     UInt32,
    product_id  String,
    name        String,
    category    LowCardinality(String),
    subcategory LowCardinality(String),
    brand       LowCardinality(String),
    unit        LowCardinality(String),
    price       Decimal(18, 2),
    cost_price  Decimal(18, 2),
    currency    LowCardinality(String),
    updated_at  DateTime64(3, 'UTC')
)
ENGINE = ReplacingMergeTree(updated_at)
ORDER BY (shop_id, product_id);

CREATE TABLE IF NOT EXISTS sales.dim_date
(
    date        Date,
    year        UInt16,
    quarter     UInt8,
    month       UInt8,
    month_name  String,
    day         UInt8,
    week        UInt8,
    day_of_week UInt8,
    is_weekend  UInt8
)
ENGINE = ReplacingMergeTree
ORDER BY date;

INSERT INTO sales.dim_date
SELECT d, toYear(d), toQuarter(d), toMonth(d), monthName(d), toDayOfMonth(d),
       toISOWeek(d), toDayOfWeek(d), toDayOfWeek(d) >= 6
FROM (SELECT toDate('2024-01-01') + number AS d FROM numbers(3653));

-- Факт: одна строка на позицию заказа и событие.
-- created   - заказ оформлен, деньги ещё не признаны (revenue/cost/commission/profit = 0);
-- paid      - оплата, положительные значения;
-- cancelled / returned - сторно оплаты, qty и суммы отрицательные.
-- Повторная доставка события схлопывается ReplacingMergeTree (ключ + ingested_at как версия).
CREATE TABLE IF NOT EXISTS sales.fact_sales
(
    order_id     String,
    line_no      UInt16,
    event_id     UUID,
    shop_id      UInt32,
    order_ts     DateTime64(3, 'UTC'),
    client_id    UInt64,
    seller_id    UInt64,
    product_id   String,
    qty          Int32,
    price        Decimal(18, 2),
    discount     Decimal(5, 4),
    revenue      Decimal(18, 2),
    cost         Decimal(18, 2),
    commission   Decimal(18, 2),
    profit       Decimal(18, 2),
    status       LowCardinality(String),
    payment_type LowCardinality(String),
    ingested_at  DateTime64(3, 'UTC')
)
ENGINE = ReplacingMergeTree(ingested_at)
PARTITION BY toYYYYMM(order_ts)
ORDER BY (shop_id, order_ts, order_id, line_no, status);
