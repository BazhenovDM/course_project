WITH issued AS (
    SELECT date_trunc('month', t.registered_at AT TIME ZONE 'UTC')::date AS month,
        f.origin_airport_id, f.destination_airport_id, s.price
    FROM tickets t
    JOIN order_terms s ON s.order_id = t.order_id
    JOIN flight_offers a ON a.id = s.offer_id
    JOIN flights f ON f.id = a.flight_id
    WHERE t.registered_at >= (%(date_from)s::date::timestamp AT TIME ZONE 'UTC')
        AND t.registered_at < (%(date_to)s::date::timestamp AT TIME ZONE 'UTC')
), totals AS (
    SELECT month, origin_airport_id, destination_airport_id, count(*) AS ticket_count, sum(price) AS total_amount
    FROM issued GROUP BY month, origin_airport_id, destination_airport_id
)
SELECT month, origin.iata AS origin, destination.iata AS destination, ticket_count, total_amount,
    rank() OVER (PARTITION BY month ORDER BY ticket_count DESC) AS route_rank,
    round(ticket_count / sum(ticket_count) OVER (PARTITION BY month), 6) AS ticket_share
FROM totals
JOIN airports origin ON origin.id = origin_airport_id
JOIN airports destination ON destination.id = destination_airport_id
ORDER BY month, route_rank, origin.iata, destination.iata
LIMIT %(limit)s OFFSET %(offset)s
