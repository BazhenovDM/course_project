WITH calendar AS (
    SELECT %(date_from)s::date + day_offset AS day
    FROM generate_series(0, %(date_to)s::date - %(date_from)s::date - 1) AS series(day_offset)
), purchases AS (
    SELECT (o.created_at AT TIME ZONE 'UTC')::date AS day,
        EXISTS (SELECT FROM payment_attempts p WHERE p.order_id = o.id AND p.state = 'confirmed') AS paid,
        EXISTS (SELECT FROM tickets t WHERE t.order_id = o.id) AS ticketed
    FROM orders o
    WHERE o.created_at >= (%(date_from)s::date::timestamp AT TIME ZONE 'UTC')
        AND o.created_at < (%(date_to)s::date::timestamp AT TIME ZONE 'UTC')
), totals AS (
    SELECT day, count(*) AS order_count,
        count(*) FILTER (WHERE paid) AS payment_count,
        count(*) FILTER (WHERE ticketed) AS ticket_count
    FROM purchases GROUP BY day
), series AS (
    SELECT c.day, coalesce(t.order_count, 0) AS order_count, coalesce(t.payment_count, 0) AS payment_count,
        coalesce(t.ticket_count, 0) AS ticket_count
    FROM calendar c LEFT JOIN totals t USING (day)
)
SELECT *, round(payment_count::numeric / nullif(order_count, 0), 6) AS order_to_payment,
    round(ticket_count::numeric / nullif(order_count, 0), 6) AS order_to_ticket,
    ticket_count - lag(ticket_count) OVER (ORDER BY day) AS ticket_change
FROM series ORDER BY day
LIMIT %(limit)s OFFSET %(offset)s
