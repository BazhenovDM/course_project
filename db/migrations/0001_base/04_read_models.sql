CREATE VIEW v_order_summary AS
SELECT o.id AS order_id, o.customer_id, o.passenger_id, o.state AS stored_state,
    CASE WHEN o.state = 'ready_to_pay' AND h.expires_at <= clock_timestamp()
        THEN 'hold_expired' ELSE o.state::text END AS state,
    o.created_at, s.offer_id, s.offer_version, s.price, s.currency, s.fare_terms, s.accepted_at,
    f.id AS flight_id, f.flight_number, f.departure_at, f.arrival_at,
    f.origin_airport_id, f.destination_airport_id, f.airline_id, a.fare_code,
    h.operation_id AS hold_operation_id, h.hold_number, h.confirmed_at AS hold_confirmed_at, h.expires_at,
    t.ticket_number, t.registered_at AS ticketed_at,
    EXISTS (SELECT FROM payment_attempts p WHERE p.order_id = o.id AND p.state = 'confirmed') AS is_paid,
    c.id AS support_case_id, c.reason AS support_reason
FROM orders o
JOIN order_terms s ON s.order_id = o.id
JOIN flight_offers a ON a.id = s.offer_id
JOIN flights f ON f.id = a.flight_id
LEFT JOIN holds h ON h.order_id = o.id
LEFT JOIN tickets t ON t.order_id = o.id
LEFT JOIN support_cases c ON c.order_id = o.id AND c.state = 'open';

CREATE VIEW v_open_support_cases AS
SELECT c.id, c.order_id, c.reason, c.state, c.opened_at, c.resolved_at, c.resolution,
    c.supplier_operation_id, c.payment_attempt_id,
    CASE WHEN s.id IS NOT NULL THEN s.kind::text WHEN p.id IS NOT NULL THEN 'payment' END AS source_type,
    coalesce(s.state, p.state) AS source_state
FROM support_cases c
LEFT JOIN supplier_operations s ON s.id = c.supplier_operation_id
LEFT JOIN payment_attempts p ON p.id = c.payment_attempt_id
WHERE c.state = 'open';

CREATE MATERIALIZED VIEW mv_daily_payments AS
SELECT (result_at AT TIME ZONE 'UTC')::date AS payment_day, count(*) AS payment_count, sum(amount) AS total_amount
FROM payment_attempts
WHERE state = 'confirmed'
GROUP BY 1;
