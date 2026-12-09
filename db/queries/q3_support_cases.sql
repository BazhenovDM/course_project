WITH selected AS MATERIALIZED (
    (
        SELECT id, opened_at FROM v_open_support_cases
        WHERE %(state)s::case_state = 'open'
            AND (%(reason)s::case_reason IS NULL OR reason = %(reason)s)
            AND (%(date_from)s::timestamptz IS NULL OR opened_at >= %(date_from)s)
            AND (%(date_to)s::timestamptz IS NULL OR opened_at < %(date_to)s)
        ORDER BY opened_at, id
        LIMIT %(limit)s OFFSET %(offset)s
    ) UNION ALL (
        SELECT id, opened_at FROM support_cases
        WHERE %(state)s::case_state = 'resolved' AND state = 'resolved'
            AND (%(reason)s::case_reason IS NULL OR reason = %(reason)s)
            AND (%(date_from)s::timestamptz IS NULL OR opened_at >= %(date_from)s)
            AND (%(date_to)s::timestamptz IS NULL OR opened_at < %(date_to)s)
        ORDER BY opened_at, id
        LIMIT %(limit)s OFFSET %(offset)s
    )
)
SELECT c.*, CASE WHEN s.id IS NOT NULL THEN s.kind::text WHEN p.id IS NOT NULL THEN 'payment' END AS source_type,
    coalesce(s.state, p.state) AS source_state, %(as_of)s::timestamptz - c.opened_at AS age
FROM selected k
JOIN support_cases c ON c.id = k.id
LEFT JOIN supplier_operations s ON s.id = c.supplier_operation_id
LEFT JOIN payment_attempts p ON p.id = c.payment_attempt_id
ORDER BY k.opened_at, k.id
