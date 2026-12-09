-- Historical fixtures use explicit UTC timestamps and pass the same constraints and audit as live data.
INSERT INTO orders (id, customer_id, passenger_id, state, created_at) OVERRIDING SYSTEM VALUE
SELECT order_id, customer_id, passenger_id,
    CASE
        WHEN scenario IN ('hold_unknown', 'payment_unknown', 'issue_unknown', 'issue_declined', 'paid_hold_expired')
            THEN 'review'::order_state
        WHEN scenario = 'payment_declined' THEN 'ready_to_pay'
        WHEN scenario = 'ticketed_after_decline' THEN 'ticketed'
        ELSE scenario::order_state
    END, created_at
FROM generated_orders ORDER BY order_id;

INSERT INTO order_terms (order_id, offer_id, offer_version, price, currency, fare_terms, accepted_at)
SELECT g.order_id, g.offer_id, f.version, f.price, f.currency, f.fare_terms, g.created_at
FROM generated_orders g JOIN flight_offers f ON f.id = g.offer_id;

INSERT INTO supplier_operations (order_id, kind, state, registered_at, result_at, confirmation_ref, decline_reason)
SELECT order_id, 'hold',
    CASE scenario WHEN 'awaiting_hold' THEN 'pending'::operation_state
                  WHEN 'hold_rejected' THEN 'declined'
                  WHEN 'hold_unknown' THEN 'unknown' ELSE 'confirmed' END,
    created_at, CASE WHEN scenario NOT IN ('awaiting_hold', 'hold_unknown') THEN created_at + interval '1 minute' END,
    CASE WHEN scenario NOT IN ('awaiting_hold', 'hold_rejected', 'hold_unknown') THEN 'DEMO-H-' || order_id END,
    CASE WHEN scenario = 'hold_rejected' THEN 'Отказ поставщика' END
FROM generated_orders;

INSERT INTO holds (order_id, operation_id, hold_number, confirmed_at, expires_at)
SELECT s.order_id, s.id, s.confirmation_ref, s.result_at, s.result_at + interval '15 minutes'
FROM supplier_operations s JOIN generated_orders g ON g.order_id = s.order_id
WHERE s.kind = 'hold' AND s.state = 'confirmed';

INSERT INTO payment_attempts (
    order_id, request_key, provider_payment_id, state, registered_at, result_at, amount, currency
)
SELECT g.order_id, md5('decline-' || g.order_id)::uuid, 'DEMO-P-DECLINE-' || g.order_id, 'declined',
    g.created_at + interval '2 minutes', g.created_at + interval '3 minutes', t.price, t.currency
FROM generated_orders g JOIN order_terms t ON t.order_id = g.order_id
WHERE g.scenario = 'ticketed_after_decline';

INSERT INTO payment_attempts (
    order_id, request_key, provider_payment_id, state, registered_at, result_at, amount, currency
)
SELECT g.order_id, md5('payment-' || g.order_id)::uuid, 'DEMO-P-' || g.order_id,
    CASE g.scenario WHEN 'awaiting_payment' THEN 'pending'::operation_state
                    WHEN 'payment_unknown' THEN 'unknown'
                    WHEN 'payment_declined' THEN 'declined' ELSE 'confirmed' END,
    g.created_at + interval '4 minutes',
    CASE WHEN g.scenario = 'paid_hold_expired' THEN g.created_at + interval '18 minutes'
         WHEN g.scenario NOT IN ('awaiting_payment', 'payment_unknown') THEN g.created_at + interval '5 minutes' END,
    t.price, t.currency
FROM generated_orders g JOIN order_terms t ON t.order_id = g.order_id
WHERE g.scenario NOT IN ('awaiting_hold', 'hold_rejected', 'hold_unknown', 'ready_to_pay');

INSERT INTO supplier_operations (order_id, kind, state, registered_at, result_at, confirmation_ref, decline_reason)
SELECT order_id, 'issue',
    CASE scenario WHEN 'issue_unknown' THEN 'unknown'::operation_state
                  WHEN 'issue_declined' THEN 'declined' ELSE 'confirmed' END,
    created_at + interval '6 minutes',
    CASE WHEN scenario <> 'issue_unknown' THEN created_at + interval '7 minutes' END,
    CASE WHEN scenario IN ('ticketed', 'ticketed_after_decline') THEN 'DEMO-T-' || order_id END,
    CASE WHEN scenario = 'issue_declined' THEN 'Выпуск отклонён поставщиком' END
FROM generated_orders
WHERE scenario IN ('ticketed', 'ticketed_after_decline', 'issue_unknown', 'issue_declined');

INSERT INTO tickets (order_id, operation_id, ticket_number, registered_at)
SELECT s.order_id, s.id, s.confirmation_ref, s.result_at
FROM supplier_operations s JOIN generated_orders g ON g.order_id = s.order_id
WHERE s.kind = 'issue' AND s.state = 'confirmed';

INSERT INTO support_cases (order_id, reason, supplier_operation_id, payment_attempt_id, opened_at)
SELECT g.order_id, g.scenario::case_reason, s.id, p.id, g.created_at + CASE g.scenario
    WHEN 'hold_unknown' THEN interval '1 minute'
    WHEN 'payment_unknown' THEN interval '5 minutes'
    WHEN 'paid_hold_expired' THEN interval '18 minutes'
    ELSE interval '7 minutes' END
FROM generated_orders g
LEFT JOIN supplier_operations s ON s.order_id = g.order_id AND (
    (g.scenario = 'hold_unknown' AND s.kind = 'hold')
    OR (g.scenario IN ('issue_unknown', 'issue_declined') AND s.kind = 'issue')
)
LEFT JOIN payment_attempts p ON p.order_id = g.order_id AND g.scenario = 'payment_unknown'
WHERE g.scenario IN ('hold_unknown', 'payment_unknown', 'issue_unknown', 'issue_declined', 'paid_hold_expired');

INSERT INTO order_events (order_id, code, occurred_at, supplier_operation_id, payment_attempt_id, support_case_id, basis)
SELECT g.order_id, 'order_created', g.created_at, s.id, NULL::bigint, NULL::bigint, 'Приняты условия, запрошено удержание'
    FROM generated_orders g JOIN supplier_operations s ON s.order_id = g.order_id AND s.kind = 'hold'
UNION ALL
SELECT s.order_id, s.kind::text || '_' || s.state::text,
    coalesce(s.result_at, s.registered_at + interval '1 minute'), s.id, NULL, c.id,
    coalesce(s.confirmation_ref, s.decline_reason, 'Ответ поставщика неизвестен')
    FROM supplier_operations s JOIN generated_orders g ON g.order_id = s.order_id
    LEFT JOIN support_cases c ON c.supplier_operation_id = s.id
    WHERE s.state <> 'pending'
UNION ALL
SELECT p.order_id, 'payment_started', p.registered_at, NULL, p.id, NULL, 'Зарегистрирована попытка оплаты'
    FROM payment_attempts p JOIN generated_orders g ON g.order_id = p.order_id
UNION ALL
SELECT p.order_id, 'payment_' || p.state::text, coalesce(p.result_at, p.registered_at + interval '1 minute'),
    NULL, p.id, c.id, p.provider_payment_id
    FROM payment_attempts p JOIN generated_orders g ON g.order_id = p.order_id
    LEFT JOIN support_cases c ON c.payment_attempt_id = p.id WHERE p.state <> 'pending'
UNION ALL
SELECT s.order_id, 'issue_started', s.registered_at, s.id, NULL, NULL, 'Зарегистрирован выпуск'
    FROM supplier_operations s JOIN generated_orders g ON g.order_id = s.order_id WHERE s.kind = 'issue'
UNION ALL
SELECT order_id, 'paid_hold_expired', opened_at, NULL, NULL, id, 'Оплата подтверждена после истечения удержания'
    FROM support_cases c WHERE c.reason = 'paid_hold_expired'
      AND EXISTS (SELECT FROM generated_orders g WHERE g.order_id = c.order_id);
