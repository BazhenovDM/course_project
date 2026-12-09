SELECT o.id AS order_id, o.customer_id, h.hold_number, h.confirmed_at, h.expires_at
FROM holds h JOIN orders o ON o.id = h.order_id
WHERE h.confirmed_at <= %(as_of)s AND h.expires_at > %(as_of)s
    AND h.expires_at <= %(as_of)s + make_interval(mins => %(minutes)s)
    AND NOT EXISTS (
        SELECT FROM payment_attempts p
        WHERE p.order_id = o.id AND p.state = 'confirmed' AND p.result_at <= %(as_of)s
    )
ORDER BY h.expires_at, o.id
LIMIT %(limit)s OFFSET %(offset)s
