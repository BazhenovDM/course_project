SELECT summary.*, latest.id AS latest_payment_attempt_id, latest.state AS latest_payment_state,
    latest.registered_at AS latest_payment_registered_at, latest.amount AS latest_payment_amount
FROM v_order_summary summary
LEFT JOIN LATERAL (
    SELECT p.id, p.state, p.registered_at, p.amount
    FROM payment_attempts p WHERE p.order_id = summary.order_id
    ORDER BY p.registered_at DESC, p.id DESC LIMIT 1
) latest ON true
WHERE summary.customer_id = %(customer_id)s
    AND (%(state)s::text IS NULL OR summary.state = %(state)s)
    AND (%(date_from)s::timestamptz IS NULL OR summary.created_at >= %(date_from)s)
    AND (%(date_to)s::timestamptz IS NULL OR summary.created_at < %(date_to)s)
ORDER BY summary.created_at DESC, summary.order_id DESC
LIMIT %(limit)s OFFSET %(offset)s
