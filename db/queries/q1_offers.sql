SELECT a.id AS offer_id, a.version AS offer_version, a.fare_code, a.price, a.currency, a.fare_terms,
    f.id AS flight_id, f.flight_number, f.departure_at, f.arrival_at,
    origin.iata AS origin, destination.iata AS destination,
    l.code AS airline_code, l.name AS airline_name
FROM airports origin
JOIN flights f ON f.origin_airport_id = origin.id
JOIN airports destination ON destination.id = f.destination_airport_id
JOIN airlines l ON l.id = f.airline_id
JOIN flight_offers a ON a.flight_id = f.id
WHERE origin.iata = %(origin)s AND destination.iata = %(destination)s
    AND f.departure_at >= (%(departure_date)s::date::timestamp AT TIME ZONE origin.time_zone)
    AND f.departure_at < ((%(departure_date)s::date + 1)::timestamp AT TIME ZONE origin.time_zone)
    AND f.departure_at > %(as_of)s
    AND a.is_active
    AND (%(max_price)s::numeric IS NULL OR a.price <= %(max_price)s)
ORDER BY CASE WHEN %(sort)s = 'price' THEN a.price END,
    CASE WHEN %(sort)s = '-price' THEN a.price END DESC, f.departure_at, a.id
LIMIT %(limit)s OFFSET %(offset)s
