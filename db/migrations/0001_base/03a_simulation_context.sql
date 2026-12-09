CREATE FUNCTION supplier_simulation_context(target_operation bigint)
RETURNS TABLE (kind operation_kind, state operation_state, departure_at timestamptz, expires_at timestamptz, as_of timestamptz)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, air, pg_temp AS $$
DECLARE
    target_order bigint;
BEGIN
    SELECT order_id INTO target_order FROM supplier_operations WHERE id = target_operation;
    PERFORM lock_order(target_order);
    RETURN QUERY
        SELECT s.kind, s.state, f.departure_at, h.expires_at, clock_timestamp()
        FROM supplier_operations s
        JOIN order_terms t ON t.order_id = s.order_id
        JOIN flight_offers a ON a.id = t.offer_id
        JOIN flights f ON f.id = a.flight_id
        LEFT JOIN holds h ON h.order_id = s.order_id
        WHERE s.id = target_operation;
END;
$$;
