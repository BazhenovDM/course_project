ALTER TABLE flight_offers ADD COLUMN is_active boolean NOT NULL DEFAULT true;

CREATE OR REPLACE FUNCTION offer_available(offer flight_offers) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog, air, pg_temp AS $$ SELECT offer.is_active $$;

GRANT INSERT (is_active), UPDATE (is_active) ON flight_offers TO air_app;
