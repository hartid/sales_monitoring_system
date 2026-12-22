-- Витрины: обновляемые материализованные представления (полный пересчёт каждые 30 секунд).
-- FINAL нужен, чтобы дубли событий не попадали в агрегаты до фонового слияния.
SET allow_experimental_refreshable_materialized_view = 1;

CREATE MATERIALIZED VIEW IF NOT EXISTS sales.mart_daily_shop
REFRESH EVERY 30 SECOND
ENGINE = MergeTree ORDER BY (shop_id, day)
AS
SELECT
    shop_id                                                   AS shop_id,
    toDate(order_ts, 'UTC')                                   AS day,
    uniqExactIf(order_id, status = 'paid')                    AS orders_cnt,
    sumIf(revenue, status = 'paid')                           AS paid_revenue,
    -sumIf(revenue, status IN ('cancelled', 'returned'))      AS refunds,
    sum(revenue)                                              AS net_revenue,
    sum(cost)                                                 AS total_cost,
    sum(commission)                                           AS total_commission,
    sum(profit)                                               AS net_profit,
    sumIf(qty, status != 'created')                           AS units,
    if(orders_cnt = 0, 0., round(toFloat64(paid_revenue) / orders_cnt, 2)) AS avg_check
FROM sales.fact_sales FINAL
GROUP BY shop_id, day;

CREATE MATERIALIZED VIEW IF NOT EXISTS sales.mart_daily_product
REFRESH EVERY 30 SECOND
ENGINE = MergeTree ORDER BY (shop_id, day, product_id)
AS
SELECT
    f.shop_id                                                 AS shop_id,
    toDate(f.order_ts, 'UTC')                                 AS day,
    f.product_id                                              AS product_id,
    if(p.p_name = '', f.product_id, p.p_name)                 AS product_name,
    if(p.p_brand = '', 'unknown', p.p_brand)                  AS brand,
    if(p.p_category = '', 'unknown', p.p_category)            AS category,
    if(p.p_subcategory = '', 'unknown', p.p_subcategory)      AS subcategory,
    sumIf(f.qty, f.status != 'created')                       AS units,
    uniqExactIf(f.order_id, f.status = 'paid')                AS orders_cnt,
    sum(f.revenue)                                            AS net_revenue,
    sum(f.cost)                                               AS total_cost,
    sum(f.commission)                                         AS total_commission,
    sum(f.profit)                                             AS net_profit
FROM (SELECT shop_id, order_ts, order_id, product_id, qty, revenue, cost, commission, profit, status
      FROM sales.fact_sales FINAL) AS f
LEFT JOIN (SELECT shop_id AS p_shop_id, product_id AS p_product_id, name AS p_name, brand AS p_brand,
                  category AS p_category, subcategory AS p_subcategory
           FROM sales.dim_product FINAL) AS p
    ON f.shop_id = p.p_shop_id AND f.product_id = p.p_product_id
GROUP BY shop_id, day, product_id, product_name, brand, category, subcategory;

CREATE MATERIALIZED VIEW IF NOT EXISTS sales.mart_daily_seller
REFRESH EVERY 30 SECOND
ENGINE = MergeTree ORDER BY (shop_id, day, seller_id)
AS
SELECT
    f.shop_id                                                 AS shop_id,
    toDate(f.order_ts, 'UTC')                                 AS day,
    f.seller_id                                               AS seller_id,
    if(s.s_name = '', toString(f.seller_id), s.s_name)        AS seller_name,
    if(s.s_region = '', 'unknown', s.s_region)                AS region,
    uniqExactIf(f.order_id, f.status = 'paid')                AS orders_cnt,
    sumIf(f.revenue, f.status = 'paid')                       AS paid_revenue,
    sum(f.revenue)                                            AS net_revenue,
    sum(f.cost)                                               AS total_cost,
    sum(f.commission)                                         AS total_commission,
    sum(f.profit)                                             AS net_profit
FROM (SELECT shop_id, order_ts, order_id, seller_id, revenue, cost, commission, profit, status
      FROM sales.fact_sales FINAL) AS f
LEFT JOIN (SELECT shop_id AS s_shop_id, seller_id AS s_seller_id, full_name AS s_name, region AS s_region
           FROM sales.dim_seller FINAL) AS s
    ON f.shop_id = s.s_shop_id AND f.seller_id = s.s_seller_id
GROUP BY shop_id, day, seller_id, seller_name, region;

CREATE MATERIALIZED VIEW IF NOT EXISTS sales.mart_daily_segment
REFRESH EVERY 30 SECOND
ENGINE = MergeTree ORDER BY (shop_id, day, segment, region)
AS
SELECT
    f.shop_id                                                 AS shop_id,
    toDate(f.order_ts, 'UTC')                                 AS day,
    if(c.c_segment = '', 'unknown', c.c_segment)              AS segment,
    if(s.s_region = '', 'unknown', s.s_region)                AS region,
    uniqExactIf(f.order_id, f.status = 'paid')                AS orders_cnt,
    sumIf(f.revenue, f.status = 'paid')                       AS paid_revenue,
    sum(f.revenue)                                            AS net_revenue,
    sum(f.profit)                                             AS net_profit,
    if(orders_cnt = 0, 0., round(toFloat64(paid_revenue) / orders_cnt, 2)) AS avg_check
FROM (SELECT shop_id, order_ts, order_id, client_id, seller_id, revenue, profit, status
      FROM sales.fact_sales FINAL) AS f
LEFT JOIN (SELECT shop_id AS c_shop_id, client_id AS c_client_id, segment AS c_segment
           FROM sales.dim_client FINAL) AS c
    ON f.shop_id = c.c_shop_id AND f.client_id = c.c_client_id
LEFT JOIN (SELECT shop_id AS s_shop_id, seller_id AS s_seller_id, region AS s_region
           FROM sales.dim_seller FINAL) AS s
    ON f.shop_id = s.s_shop_id AND f.seller_id = s.s_seller_id
GROUP BY shop_id, day, segment, region;
