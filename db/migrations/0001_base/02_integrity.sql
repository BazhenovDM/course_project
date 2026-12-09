CREATE FUNCTION reject(code text, detail text DEFAULT NULL) RETURNS void
LANGUAGE plpgsql SET search_path = pg_catalog, air, pg_temp AS $$
BEGIN
    IF detail IS NULL THEN
        RAISE EXCEPTION USING MESSAGE = code;
    END IF;
    RAISE EXCEPTION USING MESSAGE = code, DETAIL = detail;
END;
$$;

CREATE FUNCTION validate_airport() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, air, pg_temp AS $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_timezone_names WHERE name = NEW.time_zone)
        OR NEW.time_zone LIKE 'posix/%' OR NEW.time_zone LIKE 'right/%' THEN
        PERFORM reject('INVALID_TIME_ZONE');
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER validate_airport_zone BEFORE INSERT OR UPDATE OF time_zone ON airports
FOR EACH ROW EXECUTE FUNCTION validate_airport();

CREATE FUNCTION protect_used_flight() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, air, pg_temp AS $$
BEGIN
    IF NEW IS NOT DISTINCT FROM OLD THEN
        RETURN NEW;
    END IF;
    IF EXISTS (
        SELECT FROM flight_offers f JOIN order_terms s ON s.offer_id = f.id
        WHERE f.flight_id = OLD.id
    ) THEN
        PERFORM reject('ENTITY_IN_USE');
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER protect_used_flight BEFORE UPDATE ON flights
FOR EACH ROW EXECUTE FUNCTION protect_used_flight();

CREATE FUNCTION protect_used_passenger() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, air, pg_temp AS $$
BEGIN
    IF NEW IS DISTINCT FROM OLD AND EXISTS (SELECT FROM orders WHERE passenger_id = OLD.id) THEN
        PERFORM reject('ENTITY_IN_USE');
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER protect_used_passenger BEFORE UPDATE ON passengers
FOR EACH ROW EXECUTE FUNCTION protect_used_passenger();

CREATE FUNCTION offer_available(offer flight_offers) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog, air, pg_temp AS $$ SELECT true $$;

CREATE FUNCTION set_offer_version() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, air, pg_temp AS $$
BEGIN
    IF (NEW.flight_id, NEW.fare_code) IS DISTINCT FROM (OLD.flight_id, OLD.fare_code) THEN
        PERFORM reject('OFFER_IDENTITY_IMMUTABLE');
    END IF;
    NEW.version := OLD.version + CASE
        WHEN (NEW.price, NEW.fare_terms, offer_available(NEW))
          IS DISTINCT FROM (OLD.price, OLD.fare_terms, offer_available(OLD))
        THEN 1 ELSE 0 END;
    RETURN NEW;
END;
$$;

CREATE TRIGGER offer_version BEFORE UPDATE ON flight_offers
FOR EACH ROW EXECUTE FUNCTION set_offer_version();

CREATE FUNCTION validate_hold() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, air, pg_temp AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM supplier_operations s
        WHERE s.order_id = NEW.order_id AND s.id = NEW.operation_id
          AND s.kind = 'hold' AND s.state = 'confirmed'
          AND s.confirmation_ref = NEW.hold_number AND s.result_at = NEW.confirmed_at
    ) THEN
        PERFORM reject('INVALID_HOLD_OPERATION');
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER validate_hold BEFORE INSERT OR UPDATE ON holds
FOR EACH ROW EXECUTE FUNCTION validate_hold();

CREATE FUNCTION validate_ticket() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, air, pg_temp AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM supplier_operations s
        WHERE s.order_id = NEW.order_id AND s.id = NEW.operation_id
          AND s.kind = 'issue' AND s.state = 'confirmed'
          AND s.confirmation_ref = NEW.ticket_number AND s.result_at = NEW.registered_at
    ) OR NOT EXISTS (
        SELECT FROM payment_attempts p WHERE p.order_id = NEW.order_id AND p.state = 'confirmed'
    ) THEN
        PERFORM reject('TICKET_PREREQUISITES');
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER validate_ticket BEFORE INSERT OR UPDATE ON tickets
FOR EACH ROW EXECUTE FUNCTION validate_ticket();

CREATE FUNCTION validate_case_origin() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, air, pg_temp AS $$
BEGIN
    IF NEW.supplier_operation_id IS NOT NULL AND NOT EXISTS (
        SELECT FROM supplier_operations s
        WHERE s.order_id = NEW.order_id AND s.id = NEW.supplier_operation_id
          AND s.kind = CASE WHEN NEW.reason = 'hold_unknown' THEN 'hold'::operation_kind ELSE 'issue' END
    ) THEN
        PERFORM reject('INVALID_CASE_ORIGIN');
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER validate_case_origin BEFORE INSERT OR UPDATE ON support_cases
FOR EACH ROW EXECUTE FUNCTION validate_case_origin();

CREATE FUNCTION audit_changes() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, air, pg_temp AS $$
BEGIN
    INSERT INTO audit_log (entity, entity_id, operation, previous_values, new_values)
    VALUES (TG_TABLE_NAME, coalesce(NEW.id, OLD.id), TG_OP,
            CASE WHEN TG_OP <> 'INSERT' THEN to_jsonb(OLD) END,
            CASE WHEN TG_OP <> 'DELETE' THEN to_jsonb(NEW) END);
    RETURN NULL;
END;
$$;

CREATE TRIGGER audit_orders AFTER INSERT OR UPDATE OR DELETE ON orders
FOR EACH ROW EXECUTE FUNCTION audit_changes();
CREATE TRIGGER audit_payments AFTER INSERT OR UPDATE OR DELETE ON payment_attempts
FOR EACH ROW EXECUTE FUNCTION audit_changes();
