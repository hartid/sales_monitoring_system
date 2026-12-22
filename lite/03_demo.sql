-- Only executed by the ClickHouse image on a brand new data volume.
INSERT INTO sales.dim_shop VALUES (1,'Демо-магазин',0.10,'RUB',now(),now());
INSERT INTO sales.dim_product SELECT 1,toString(number),concat('Товар ',toString(number)),if(number%2,'Спорт','Дом'),'Демо',if(number%3,'Маяк','Волна'),'шт',1000,600,'RUB',now() FROM numbers(12);
INSERT INTO sales.dim_client SELECT 1,number,'Демо','','Москва','Постоянные',now() FROM numbers(10);
INSERT INTO sales.dim_seller SELECT 1,number,concat('Продавец ',toString(number)),'Москва',NULL,now() FROM numbers(3);
INSERT INTO sales.fact_sales SELECT concat('demo-',toString(number)),1,generateUUIDv4(),1,now()-toIntervalDay(number%7),number%10,number%3,toString(number%12),1,1000,0,1000,600,100,300,'paid','card',now() FROM numbers(500);
