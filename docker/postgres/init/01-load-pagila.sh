#!/usr/bin/env bash
set -euo pipefail

echo "Loading Pagila schema into database '${POSTGRES_DB}'..."
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -f /opt/pagila/pagila-schema.sql

echo "Loading Pagila data into database '${POSTGRES_DB}'..."
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -f /opt/pagila/pagila-data.sql

echo "Verifying 2025 coverage in payment and rental tables..."
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
DO $$
DECLARE
    payments_2025 bigint;
    rentals_2025 bigint;
    max_payment_year int;
    year_shift int;
    part_rec record;
    new_start timestamptz;
    new_end timestamptz;
    part_idx int := 0;
BEGIN
    SELECT COUNT(*) INTO payments_2025
    FROM public.payment
    WHERE payment_date >= '2025-01-01'::timestamptz
      AND payment_date < '2026-01-01'::timestamptz;

    SELECT COUNT(*) INTO rentals_2025
    FROM public.rental
    WHERE rental_date >= '2025-01-01'::timestamptz
      AND rental_date < '2026-01-01'::timestamptz;

    IF payments_2025 = 0 OR rentals_2025 = 0 THEN
        SELECT EXTRACT(YEAR FROM MAX(payment_date))::int INTO max_payment_year FROM public.payment;
        year_shift := 2025 - COALESCE(max_payment_year, 2025);

        IF year_shift <> 0 THEN
            RAISE NOTICE 'Shifting Pagila timestamps by % years to land in 2025...', year_shift;

            -- Create 2025 monthly partitions on payment if missing before moving rows
            FOR part_idx IN 1..12 LOOP
                new_start := make_timestamptz(2025, part_idx, 1, 0, 0, 0, 'UTC');
                new_end := new_start + interval '1 month';
                EXECUTE format(
                    'CREATE TABLE IF NOT EXISTS public.payment_p2025_%s PARTITION OF public.payment FOR VALUES FROM (%L) TO (%L)',
                    lpad(part_idx::text, 2, '0'),
                    new_start,
                    new_end
                );
            END LOOP;

            UPDATE public.rental
            SET rental_date = rental_date + make_interval(years => year_shift),
                return_date = CASE
                    WHEN return_date IS NOT NULL THEN return_date + make_interval(years => year_shift)
                    ELSE NULL
                END;

            UPDATE public.payment
            SET payment_date = payment_date + make_interval(years => year_shift);
        END IF;
    ELSE
        RAISE NOTICE 'Pagila already includes 2025 data (payments_2025=%, rentals_2025=%).', payments_2025, rentals_2025;
    END IF;
END $$;
SQL
