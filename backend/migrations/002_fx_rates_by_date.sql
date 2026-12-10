-- Для схемы после 001: заменить ссылку на снапшот самостоятельной датой.
-- История курсов сохраняется; дата переносится из snapshot_batches.as_of_date.
BEGIN;

LOCK TABLE snapshot_batches, fx_rates IN ACCESS EXCLUSIVE MODE;

ALTER TABLE fx_rates ADD COLUMN as_of_date DATE;

UPDATE fx_rates AS f
SET as_of_date = s.as_of_date
FROM snapshot_batches AS s
WHERE s.id = f.snapshot_id;

ALTER TABLE fx_rates
    ALTER COLUMN as_of_date SET NOT NULL,
    DROP CONSTRAINT fx_rates_pkey,
    DROP COLUMN snapshot_id,
    ADD PRIMARY KEY (as_of_date, currency);

COMMIT;
