CREATE INDEX flights_by_route_departure ON flights (origin_airport_id, destination_airport_id, departure_at);
CREATE INDEX orders_by_customer_created ON orders (customer_id, created_at DESC, id DESC);
CREATE INDEX open_cases_by_opened ON support_cases (opened_at, id) WHERE state = 'open';
CREATE INDEX open_cases_by_reason_opened ON support_cases (reason, opened_at, id) WHERE state = 'open';
