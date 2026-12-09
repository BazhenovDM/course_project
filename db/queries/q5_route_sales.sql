SELECT origin.iata AS origin, destination.iata AS destination,
    count(*) AS ticket_count, sum(s.price) AS total_amount
FROM tickets t
JOIN order_terms s ON s.order_id = t.order_id
JOIN flight_offers a ON a.id = s.offer_id
JOIN flights f ON f.id = a.flight_id
JOIN airports origin ON origin.id = f.origin_airport_id
JOIN airports destination ON destination.id = f.destination_airport_id
WHERE t.registered_at >= %(date_from)s AND t.registered_at < %(date_to)s
GROUP BY origin.iata, destination.iata
HAVING count(*) >= %(min_sales)s
ORDER BY ticket_count DESC, origin.iata, destination.iata
LIMIT %(limit)s OFFSET %(offset)s
