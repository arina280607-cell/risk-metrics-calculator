-- Только для старой схемы, где валюта и условия купона лежат в снэпшотах.
-- Вся история цен, номиналов, дюрации и выпуклости сохраняется.
BEGIN;

LOCK TABLE instruments, instrument_parameters IN ACCESS EXCLUSIVE MODE;

DO $$
DECLARE
    conflicting_isin VARCHAR(12);
BEGIN
    SELECT isin INTO conflicting_isin
    FROM instrument_parameters
    GROUP BY isin
    HAVING COUNT(DISTINCT (currency, coupon_type, coupon_payments_per_year)) > 1
    ORDER BY isin
    LIMIT 1;

    IF FOUND THEN
        RAISE EXCEPTION
            'ISIN % has different currency or coupon terms across snapshots',
            conflicting_isin;
    END IF;
END;
$$;

ALTER TABLE instruments
    ADD COLUMN currency VARCHAR(3),
    ADD COLUMN coupon_type TEXT CHECK (coupon_type IN ('fixed', 'floating')),
    ADD COLUMN coupon_payments_per_year INTEGER CHECK (coupon_payments_per_year > 0);

UPDATE instruments AS i
SET currency = p.currency,
    coupon_type = p.coupon_type,
    coupon_payments_per_year = p.coupon_payments_per_year
FROM (
    SELECT DISTINCT isin, currency, coupon_type, coupon_payments_per_year
    FROM instrument_parameters
) AS p
WHERE i.isin = p.isin;

-- PostgreSQL также удаляет старый внешний ключ, использовавший currency.
-- В новой схеме наличие курса проверяется загрузчиком перед публикацией.
ALTER TABLE instrument_parameters
    DROP COLUMN currency,
    DROP COLUMN coupon_type,
    DROP COLUMN coupon_payments_per_year;

COMMIT;
