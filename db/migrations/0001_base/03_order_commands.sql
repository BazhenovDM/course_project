CREATE FUNCTION lock_order(target_order bigint, buyer bigint DEFAULT NULL) RETURNS orders
LANGUAGE plpgsql SET search_path = pg_catalog, air, pg_temp AS $$
DECLARE
    purchase orders%ROWTYPE;
BEGIN
    SELECT * INTO purchase FROM orders
    WHERE id = target_order AND (buyer IS NULL OR customer_id = buyer)
    FOR UPDATE;
    IF NOT FOUND THEN
        PERFORM reject('NOT_FOUND');
    END IF;
    RETURN purchase;
END;
$$;

CREATE FUNCTION add_event(
    target_order bigint, event_code text, event_basis text,
    supplier_id bigint DEFAULT NULL, payment_id bigint DEFAULT NULL, case_id bigint DEFAULT NULL
) RETURNS void
LANGUAGE sql SET search_path = pg_catalog, air, pg_temp AS $$
    INSERT INTO order_events
        (order_id, code, basis, supplier_operation_id, payment_attempt_id, support_case_id)
    VALUES (target_order, event_code, event_basis, supplier_id, payment_id, case_id);
$$;

CREATE FUNCTION close_case(target_order bigint, supplier_id bigint, payment_id bigint, basis text)
RETURNS bigint
LANGUAGE sql SET search_path = pg_catalog, air, pg_temp AS $$
    UPDATE support_cases
    SET state = 'resolved', resolved_at = clock_timestamp(), resolution = basis
    WHERE order_id = target_order AND state = 'open'
      AND supplier_operation_id IS NOT DISTINCT FROM supplier_id
      AND payment_attempt_id IS NOT DISTINCT FROM payment_id
    RETURNING id;
$$;

CREATE FUNCTION open_case(
    target_order bigint, case_type case_reason, supplier_id bigint DEFAULT NULL, payment_id bigint DEFAULT NULL
) RETURNS bigint
LANGUAGE sql SET search_path = pg_catalog, air, pg_temp AS $$
    INSERT INTO support_cases (order_id, reason, supplier_operation_id, payment_attempt_id)
    VALUES (target_order, case_type, supplier_id, payment_id)
    RETURNING id;
$$;

CREATE FUNCTION hold_is_current(target_order bigint, checked_at timestamptz) RETURNS boolean
LANGUAGE sql STABLE SET search_path = pg_catalog, air, pg_temp AS $$
    SELECT EXISTS (SELECT FROM holds WHERE order_id = target_order AND expires_at > checked_at);
$$;

CREATE FUNCTION create_order(buyer bigint, passenger bigint, offered bigint, accepted_version bigint)
RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, air, pg_temp AS $$
DECLARE
    fare flight_offers%ROWTYPE;
    departure timestamptz;
    accepted timestamptz;
    new_order bigint;
    new_operation bigint;
BEGIN
    PERFORM FROM passengers WHERE id = passenger AND customer_id = buyer FOR SHARE;
    IF NOT FOUND THEN
        PERFORM reject('PASSENGER_NOT_FOUND');
    END IF;

    SELECT * INTO fare FROM flight_offers WHERE id = offered FOR SHARE;
    IF NOT FOUND THEN
        PERFORM reject('NOT_FOUND');
    END IF;
    SELECT departure_at INTO STRICT departure FROM flights WHERE id = fare.flight_id FOR SHARE;
    accepted := clock_timestamp();
    IF fare.version <> accepted_version THEN
        PERFORM reject('OFFER_CHANGED', jsonb_build_object(
            'offer_id', fare.id, 'offer_version', fare.version, 'price', fare.price::text,
            'currency', fare.currency, 'fare_terms', fare.fare_terms, 'is_active', offer_available(fare)
        )::text);
    END IF;
    IF NOT offer_available(fare) OR departure <= accepted THEN
        PERFORM reject('OFFER_UNAVAILABLE');
    END IF;

    INSERT INTO orders (customer_id, passenger_id, state, created_at)
    VALUES (buyer, passenger, 'awaiting_hold', accepted) RETURNING id INTO new_order;
    INSERT INTO order_terms (order_id, offer_id, offer_version, price, currency, fare_terms, accepted_at)
    VALUES (new_order, fare.id, fare.version, fare.price, fare.currency, fare.fare_terms, accepted);
    INSERT INTO supplier_operations (order_id, kind)
    VALUES (new_order, 'hold') RETURNING id INTO new_operation;
    PERFORM add_event(new_order, 'order_created', 'Приняты условия тарифа, запрошено удержание', new_operation);
    RETURN jsonb_build_object('order_id', new_order, 'state', 'awaiting_hold', 'operation_id', new_operation);
END;
$$;

CREATE FUNCTION supplier_result(target_operation bigint) RETURNS jsonb
LANGUAGE sql STABLE SET search_path = pg_catalog, air, pg_temp AS $$
    SELECT jsonb_build_object(
        'operation_id', s.id, 'order_id', s.order_id, 'kind', s.kind, 'state', s.state,
        'order_state', o.state, 'confirmation_ref', s.confirmation_ref, 'decline_reason', s.decline_reason,
        'expires_at', h.expires_at, 'ticket_number', t.ticket_number, 'support_case_id', c.id
    )
    FROM supplier_operations s
    JOIN orders o ON o.id = s.order_id
    LEFT JOIN holds h ON h.order_id = s.order_id
    LEFT JOIN tickets t ON t.order_id = s.order_id
    LEFT JOIN support_cases c ON c.order_id = s.order_id AND c.state = 'open'
    WHERE s.id = target_operation;
$$;

CREATE FUNCTION apply_hold_result(
    target_operation bigint, outcome operation_state, reference text DEFAULT NULL,
    expiration timestamptz DEFAULT NULL, reason text DEFAULT NULL
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, air, pg_temp AS $$
DECLARE
    operation supplier_operations%ROWTYPE;
    target_order bigint;
    answered timestamptz;
    departure timestamptz;
    case_id bigint;
    existing_expiration timestamptz;
    basis text;
BEGIN
    SELECT order_id INTO target_order FROM supplier_operations WHERE id = target_operation AND kind = 'hold';
    PERFORM lock_order(target_order);
    SELECT * INTO STRICT operation FROM supplier_operations WHERE id = target_operation;

    IF outcome IS NULL OR outcome = 'pending'
        OR (outcome = 'confirmed') IS DISTINCT FROM (reference IS NOT NULL AND expiration IS NOT NULL)
        OR (outcome <> 'confirmed' AND (reference IS NOT NULL OR expiration IS NOT NULL))
        OR (outcome = 'declined') IS DISTINCT FROM (reason IS NOT NULL)
        OR btrim(reference) = '' OR btrim(reason) = '' THEN
        PERFORM reject('RESULT_MISMATCH');
    END IF;

    IF outcome = operation.state THEN
        SELECT expires_at INTO existing_expiration FROM holds WHERE order_id = target_order;
        IF (reference, expiration, reason)
             IS DISTINCT FROM (operation.confirmation_ref, existing_expiration, operation.decline_reason) THEN
            PERFORM reject('RESULT_CONFLICT');
        END IF;
        RETURN supplier_result(target_operation);
    END IF;
    IF operation.state IN ('confirmed', 'declined') THEN
        PERFORM reject('RESULT_CONFLICT');
    END IF;

    answered := clock_timestamp();
    IF outcome = 'confirmed' THEN
        SELECT f.departure_at INTO STRICT departure
        FROM order_terms s JOIN flight_offers a ON a.id = s.offer_id JOIN flights f ON f.id = a.flight_id
        WHERE s.order_id = target_order;
        IF expiration <= answered OR expiration > departure THEN
            PERFORM reject('RESULT_MISMATCH');
        END IF;
    END IF;
    UPDATE supplier_operations SET state = outcome,
        result_at = CASE WHEN outcome <> 'unknown' THEN answered END,
        confirmation_ref = reference, decline_reason = reason WHERE id = target_operation;
    CASE outcome
        WHEN 'confirmed' THEN
            INSERT INTO holds (order_id, operation_id, hold_number, confirmed_at, expires_at)
            VALUES (target_order, target_operation, reference, answered, expiration);
            UPDATE orders SET state = 'ready_to_pay' WHERE id = target_order;
            basis := 'Поставщик подтвердил удержание ' || reference;
            case_id := close_case(target_order, target_operation, NULL, basis);
        WHEN 'declined' THEN
            UPDATE orders SET state = 'hold_rejected' WHERE id = target_order;
            basis := reason;
            case_id := close_case(target_order, target_operation, NULL, basis);
        WHEN 'unknown' THEN
            case_id := open_case(target_order, 'hold_unknown', target_operation);
            UPDATE orders SET state = 'review' WHERE id = target_order;
            basis := 'Результат удержания неизвестен';
    END CASE;
    PERFORM add_event(target_order, 'hold_' || outcome::text, basis, target_operation, NULL, case_id);
    RETURN supplier_result(target_operation);
END;
$$;

CREATE FUNCTION payment_result(target_payment bigint) RETURNS jsonb
LANGUAGE sql STABLE SET search_path = pg_catalog, air, pg_temp AS $$
    SELECT jsonb_build_object(
        'payment_attempt_id', p.id, 'order_id', p.order_id, 'request_key', p.request_key,
        'provider_payment_id', p.provider_payment_id, 'state', p.state, 'order_state', o.state,
        'amount', p.amount::text, 'currency', p.currency, 'support_case_id', c.id
    )
    FROM payment_attempts p JOIN orders o ON o.id = p.order_id
    LEFT JOIN support_cases c ON c.order_id = p.order_id AND c.state = 'open'
    WHERE p.id = target_payment;
$$;

CREATE FUNCTION start_payment(buyer bigint, target_order bigint, key uuid) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, air, pg_temp AS $$
DECLARE
    purchase orders%ROWTYPE;
    new_payment bigint;
    started timestamptz;
BEGIN
    purchase := lock_order(target_order, buyer);
    SELECT id INTO new_payment FROM payment_attempts WHERE order_id = target_order AND request_key = key;
    IF FOUND THEN
        RETURN payment_result(new_payment);
    END IF;
    IF EXISTS (SELECT FROM payment_attempts WHERE order_id = target_order AND state IN ('pending', 'unknown', 'confirmed')) THEN
        PERFORM reject('PAYMENT_ALREADY_STARTED');
    END IF;
    IF purchase.state <> 'ready_to_pay' THEN
        PERFORM reject('ORDER_STATE_CONFLICT');
    END IF;
    started := clock_timestamp();
    IF NOT hold_is_current(target_order, started) THEN
        PERFORM reject('HOLD_EXPIRED');
    END IF;

    INSERT INTO payment_attempts (order_id, request_key, provider_payment_id, registered_at, amount, currency)
    SELECT target_order, key, 'P-' || gen_random_uuid(), started, price, currency FROM order_terms
    WHERE order_id = target_order RETURNING id INTO STRICT new_payment;
    UPDATE orders SET state = 'awaiting_payment' WHERE id = target_order;
    PERFORM add_event(target_order, 'payment_started', 'Зарегистрирована попытка оплаты', NULL, new_payment);
    RETURN payment_result(new_payment);
END;
$$;

CREATE FUNCTION apply_payment_result(
    target_payment bigint, outcome operation_state, reference text, reported_amount numeric, reported_currency text
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, air, pg_temp AS $$
DECLARE
    payment payment_attempts%ROWTYPE;
    target_order bigint;
    answered timestamptz;
    case_id bigint;
    expired_case bigint;
    basis text;
BEGIN
    SELECT order_id INTO target_order FROM payment_attempts WHERE id = target_payment;
    PERFORM lock_order(target_order);
    SELECT * INTO STRICT payment FROM payment_attempts WHERE id = target_payment;

    IF outcome IS NULL OR outcome = 'pending' OR
        (reference, reported_amount, reported_currency)
          IS DISTINCT FROM (payment.provider_payment_id, payment.amount, payment.currency)
        OR scale(reported_amount) > 2 THEN
        PERFORM reject('RESULT_MISMATCH');
    END IF;
    IF outcome = payment.state THEN
        RETURN payment_result(target_payment);
    END IF;
    IF payment.state IN ('confirmed', 'declined') THEN
        PERFORM reject('RESULT_CONFLICT');
    END IF;

    answered := clock_timestamp();
    UPDATE payment_attempts SET state = outcome,
        result_at = CASE WHEN outcome <> 'unknown' THEN answered END WHERE id = target_payment;
    CASE outcome
        WHEN 'confirmed' THEN
            basis := 'Подтверждена оплата ' || reference;
            case_id := close_case(target_order, NULL, target_payment, basis);
            IF hold_is_current(target_order, answered) THEN
                UPDATE orders SET state = 'paid' WHERE id = target_order;
            ELSE
                expired_case := open_case(target_order, 'paid_hold_expired');
                UPDATE orders SET state = 'review' WHERE id = target_order;
            END IF;
        WHEN 'declined' THEN
            UPDATE orders SET state = 'ready_to_pay' WHERE id = target_order;
            basis := 'Платёжный имитатор отклонил попытку ' || reference;
            case_id := close_case(target_order, NULL, target_payment, basis);
        WHEN 'unknown' THEN
            case_id := open_case(target_order, 'payment_unknown', NULL, target_payment);
            UPDATE orders SET state = 'review' WHERE id = target_order;
            basis := 'Результат оплаты неизвестен';
    END CASE;
    PERFORM add_event(target_order, 'payment_' || outcome::text, basis, NULL, target_payment, case_id);
    IF expired_case IS NOT NULL THEN
        PERFORM add_event(target_order, 'paid_hold_expired', 'Оплата подтверждена после истечения удержания',
                          NULL, target_payment, expired_case);
    END IF;
    RETURN payment_result(target_payment);
END;
$$;

CREATE FUNCTION start_issue(buyer bigint, target_order bigint) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, air, pg_temp AS $$
DECLARE
    target_operation bigint;
    case_id bigint;
    started timestamptz;
BEGIN
    PERFORM lock_order(target_order, buyer);
    SELECT id INTO target_operation FROM supplier_operations WHERE order_id = target_order AND kind = 'issue';
    IF FOUND THEN
        RETURN supplier_result(target_operation);
    END IF;
    IF NOT EXISTS (SELECT FROM payment_attempts WHERE order_id = target_order AND state = 'confirmed') THEN
        PERFORM reject('PAYMENT_REQUIRED');
    END IF;
    started := clock_timestamp();
    IF NOT hold_is_current(target_order, started) THEN
        SELECT id INTO case_id FROM support_cases
        WHERE order_id = target_order AND state = 'open' AND reason = 'paid_hold_expired';
        IF NOT FOUND THEN
            case_id := open_case(target_order, 'paid_hold_expired');
            UPDATE orders SET state = 'review' WHERE id = target_order;
            PERFORM add_event(target_order, 'paid_hold_expired', 'Удержание истекло до регистрации выпуска',
                              NULL, NULL, case_id);
        END IF;
        RETURN jsonb_build_object(
            'order_id', target_order, 'order_state', 'review', 'operation_id', NULL,
            'support_case_id', case_id, 'reason', 'paid_hold_expired'
        );
    END IF;
    INSERT INTO supplier_operations (order_id, kind, registered_at)
    VALUES (target_order, 'issue', started) RETURNING id INTO target_operation;
    UPDATE orders SET state = 'awaiting_issue' WHERE id = target_order;
    PERFORM add_event(target_order, 'issue_started', 'Зарегистрирован запрос выпуска', target_operation);
    RETURN supplier_result(target_operation);
END;
$$;

CREATE FUNCTION apply_issue_result(
    target_operation bigint, outcome operation_state, reference text DEFAULT NULL, reason text DEFAULT NULL
) RETURNS jsonb
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, air, pg_temp AS $$
DECLARE
    operation supplier_operations%ROWTYPE;
    target_order bigint;
    answered timestamptz;
    case_id bigint;
    basis text;
BEGIN
    SELECT order_id INTO target_order FROM supplier_operations WHERE id = target_operation AND kind = 'issue';
    PERFORM lock_order(target_order);
    SELECT * INTO STRICT operation FROM supplier_operations WHERE id = target_operation;

    IF outcome IS NULL OR outcome = 'pending'
        OR (outcome = 'confirmed') IS DISTINCT FROM (reference IS NOT NULL)
        OR (outcome = 'declined') IS DISTINCT FROM (reason IS NOT NULL)
        OR btrim(reference) = '' OR btrim(reason) = '' THEN
        PERFORM reject('RESULT_MISMATCH');
    END IF;
    IF outcome = operation.state THEN
        IF (reference, reason) IS DISTINCT FROM (operation.confirmation_ref, operation.decline_reason) THEN
            PERFORM reject('RESULT_CONFLICT');
        END IF;
        RETURN supplier_result(target_operation);
    END IF;
    IF operation.state IN ('confirmed', 'declined') THEN
        PERFORM reject('RESULT_CONFLICT');
    END IF;

    answered := clock_timestamp();
    UPDATE supplier_operations SET state = outcome,
        result_at = CASE WHEN outcome <> 'unknown' THEN answered END,
        confirmation_ref = reference, decline_reason = reason WHERE id = target_operation;
    CASE outcome
        WHEN 'confirmed' THEN
            INSERT INTO tickets (order_id, operation_id, ticket_number, registered_at)
            VALUES (target_order, target_operation, reference, answered);
            UPDATE orders SET state = 'ticketed' WHERE id = target_order;
            basis := 'Подтверждён выпуск билета ' || reference;
            case_id := close_case(target_order, target_operation, NULL, basis);
        WHEN 'declined' THEN
            UPDATE support_cases SET reason = 'issue_declined'
            WHERE order_id = target_order AND supplier_operation_id = target_operation AND state = 'open'
            RETURNING id INTO case_id;
            IF NOT FOUND THEN
                case_id := open_case(target_order, 'issue_declined', target_operation);
            END IF;
            UPDATE orders SET state = 'review' WHERE id = target_order;
            basis := reason;
        WHEN 'unknown' THEN
            case_id := open_case(target_order, 'issue_unknown', target_operation);
            UPDATE orders SET state = 'review' WHERE id = target_order;
            basis := 'Результат выпуска неизвестен';
    END CASE;
    PERFORM add_event(target_order, 'issue_' || outcome::text, basis, target_operation, NULL, case_id);
    RETURN supplier_result(target_operation);
END;
$$;
