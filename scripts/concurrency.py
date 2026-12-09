import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from time import monotonic, sleep
from uuid import uuid4

import psycopg

from app.database import connect, database_name
from app.simulators import supplier_reply


def invoke(connection, order_id, key):
    return connection.execute("SELECT start_payment(1, %s, %s) AS result", (order_id, key)).fetchone()["result"]


def ready_order(name):
    with connect(dbname=name) as connection:
        offer = connection.execute("""
            SELECT a.id, a.version FROM flight_offers a JOIN flights f ON f.id = a.flight_id
            WHERE a.is_active AND f.departure_at > clock_timestamp() + interval '1 minute'
            ORDER BY f.departure_at, a.id LIMIT 1
        """).fetchone()
        passenger = connection.execute("SELECT id FROM passengers WHERE customer_id = 1 ORDER BY id LIMIT 1").fetchone()
        if not offer or not passenger:
            raise RuntimeError("Нужны карточка покупателя 1 и активный будущий вылет")
        order = connection.execute(
            "SELECT create_order(1, %s, %s, %s) AS result", (passenger["id"], offer["id"], offer["version"]),
        ).fetchone()["result"]
        supplier_reply(connection, order["operation_id"], "confirmed", None)
        return order["order_id"]


def wait_for_order_lock(observer, first, second, pending):
    deadline = monotonic() + 5
    while not pending.done() and monotonic() < deadline:
        blocked = observer.execute(
            "SELECT %s = ANY(pg_blocking_pids(%s)) AS blocked", (first.info.backend_pid, second.info.backend_pid),
        ).fetchone()["blocked"]
        if blocked:
            return
        sleep(0.01)
    raise RuntimeError("Второе соединение не ожидало блокировку первого")


def run_scenario(name, order_id, *, first_label="A", same_key=False, rollback=False):
    key_a = uuid4()
    key_b = key_a if same_key else uuid4()
    second_label = "B" if first_label == "A" else "A"

    def run_second(connection):
        try:
            result = invoke(connection, order_id, key_b)
        except psycopg.Error as error:
            connection.rollback()
            return {"error": error.diag.message_primary, "sqlstate": error.sqlstate}
        connection.commit()
        return result

    with (connect(dbname=name) as first, connect(dbname=name) as second,
          connect("owner", dbname=name, autocommit=True) as observer):
        first.execute("SET LOCAL statement_timeout = '10s'")
        second.execute("SET LOCAL statement_timeout = '10s'")
        first_result = invoke(first, order_id, key_a)
        with ThreadPoolExecutor(max_workers=1) as executor:
            pending = executor.submit(run_second, second)
            try:
                wait_for_order_lock(observer, first, second, pending)
                if rollback:
                    first.rollback()
                else:
                    first.commit()
                second_result = pending.result(timeout=10)
            finally:
                first.rollback()

        evidence = observer.execute("""
            SELECT o.state,
                (SELECT array_agg(request_key::text ORDER BY id) FROM payment_attempts WHERE order_id = o.id) AS keys,
                (SELECT array_agg(payment_attempt_id ORDER BY id) FROM order_events
                 WHERE order_id = o.id AND code = 'payment_started') AS payment_events
            FROM orders o WHERE o.id = %s
        """, (order_id,)).fetchone()

    winner = second_result if rollback else first_result
    if evidence != {
        "state": "awaiting_payment", "keys": [str(key_b if rollback else key_a)],
        "payment_events": [winner["payment_attempt_id"]],
    }:
        raise RuntimeError(f"Нарушена целостность после двухсессионного запуска: {evidence}")
    if same_key and first_result != second_result:
        raise RuntimeError("Повтор по ключу вернул другую попытку")
    if not same_key and not rollback and second_result.get("error") != "PAYMENT_ALREADY_STARTED":
        raise RuntimeError(f"Ожидался конфликт, получено: {second_result}")

    return {
        "order_id": order_id, "waiting": f"{second_label} ждало {first_label}",
        "first": first_label, "first_action": "ROLLBACK" if rollback else "COMMIT",
        "same_key": same_key, "first_result": first_result, "second_result": second_result, "stored": evidence,
    }


def main():
    parser = argparse.ArgumentParser(description="Демонстрация C1 с реальным ожиданием блокировки")
    parser.add_argument("--database", default=database_name())
    args = parser.parse_args()
    for settings in ({}, {"first_label": "B"}, {"same_key": True}, {"rollback": True}):
        print(json.dumps(run_scenario(args.database, ready_order(args.database), **settings), ensure_ascii=False))


if __name__ == "__main__":
    main()
