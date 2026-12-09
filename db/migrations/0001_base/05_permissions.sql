REVOKE ALL ON SCHEMA air FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA air FROM PUBLIC;
ALTER DEFAULT PRIVILEGES REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
GRANT USAGE ON SCHEMA air TO air_app;

GRANT SELECT, DELETE ON airports, airlines, flights, flight_offers, customers, passengers TO air_app;
GRANT INSERT (iata, name, city, time_zone), UPDATE (iata, name, city, time_zone) ON airports TO air_app;
GRANT INSERT (code, name), UPDATE (code, name) ON airlines TO air_app;
GRANT INSERT (airline_id, flight_number, origin_airport_id, destination_airport_id, departure_at, arrival_at),
      UPDATE (airline_id, flight_number, origin_airport_id, destination_airport_id, departure_at, arrival_at)
ON flights TO air_app;
GRANT INSERT (flight_id, fare_code, price, currency, fare_terms), UPDATE (price, currency, fare_terms)
ON flight_offers TO air_app;
GRANT INSERT (name, email), UPDATE (name, email) ON customers TO air_app;
GRANT INSERT (customer_id, name, birth_date), UPDATE (name, birth_date) ON passengers TO air_app;

GRANT SELECT ON orders, order_terms, holds, supplier_operations, payment_attempts, tickets, support_cases,
    order_events, v_order_summary, v_open_support_cases, mv_daily_payments TO air_app;
GRANT EXECUTE ON FUNCTION create_order(bigint, bigint, bigint, bigint),
    apply_hold_result(bigint, operation_state, text, timestamptz, text),
    start_payment(bigint, bigint, uuid),
    apply_payment_result(bigint, operation_state, text, numeric, text),
    start_issue(bigint, bigint),
    apply_issue_result(bigint, operation_state, text, text),
    reject(text, text), offer_available(flight_offers)
TO air_app;
GRANT EXECUTE ON FUNCTION supplier_simulation_context(bigint) TO air_app;
