from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from psycopg import errors, sql

from app.database import ROOT, connect
from scripts.concurrency import invoke, ready_order, run_scenario, wait_for_order_lock
from scripts.import_offers import ImportFailed, import_csv
from scripts.migrate import migrate
from scripts.refresh_payments import refresh
from scripts.seed import add_offer, reference_data
from tests.conftest import isolated_database
from tests.helpers import BUYER, STAFF, check, issue, order, paid, payment, payment_result, read, supplier


def rows_for(purchase):
    with connect("owner") as connection:
        snapshot = {
            table: connection.execute(f"SELECT * FROM {table} WHERE order_id = %s ORDER BY 1", (purchase,)).fetchall()
            for table in (
                "order_terms", "supplier_operations", "holds", "payment_attempts", "tickets", "support_cases", "order_events",
            )
        }
        snapshot["orders"] = connection.execute("SELECT * FROM orders WHERE id = %s", (purchase,)).fetchall()
        snapshot["audit_log"] = connection.execute("""
            SELECT * FROM audit_log
            WHERE (entity = 'orders' AND entity_id = %s)
               OR (entity = 'payment_attempts' AND
                   entity_id IN (SELECT id FROM payment_attempts WHERE order_id = %s))
            ORDER BY id
        """, (purchase, purchase)).fetchall()
    return snapshot


def test_A7_t1_rolls_back_order_snapshot_operation_and_audit(api, catalog):
    with connect("owner") as connection:
        connection.execute("""
            CREATE FUNCTION air.fail_last_insert() RETURNS trigger LANGUAGE plpgsql
            AS $$ BEGIN RAISE EXCEPTION 'TEST_EVENT_INSERT_FAILURE'; END; $$;
            CREATE TRIGGER fail_last_insert BEFORE INSERT ON order_events
            FOR EACH ROW EXECUTE FUNCTION air.fail_last_insert()
        """)
    try:
        with pytest.raises(errors.RaiseException, match="TEST_EVENT_INSERT_FAILURE"), connect("app") as connection:
            connection.execute("SELECT create_order(1, %s, %s, 1)",
                               (catalog["passenger_id"], catalog["offer_id"]))
        for table in ("orders", "order_terms", "supplier_operations", "order_events", "audit_log"):
            assert read(f"SELECT count(*) FROM {table}") == [{"count": 0}]
    finally:
        with connect("owner") as connection:
            connection.execute("DROP TRIGGER fail_last_insert ON order_events")
            connection.execute("DROP FUNCTION air.fail_last_insert()")
    created = order(api, catalog, hold=False)
    snapshot = rows_for(created["order_id"])
    for table in ("orders", "order_terms", "supplier_operations", "order_events", "audit_log"):
        assert len(snapshot[table]) == 1
    assert snapshot["orders"][0]["state"] == "awaiting_hold"


def test_A7_t2_duplicate_ticket_rolls_back_unknown_operation(api, catalog):
    first = order(api, catalog)["order_id"]
    paid(api, first)
    first_operation = check(issue(api, first), 200)["operation_id"]
    number = check(supplier(api, first_operation, "confirmed"), 200)["ticket_number"]
    second = order(api, catalog)["order_id"]
    paid(api, second)
    operation = check(issue(api, second), 200)["operation_id"]
    case = check(supplier(api, operation, "unknown"), 200)["support_case_id"]
    before = rows_for(second)
    with pytest.raises(errors.UniqueViolation), connect("app") as connection:
        connection.execute("SELECT apply_issue_result(%s, 'confirmed', %s)", (operation, number))
    assert rows_for(second) == before
    assert read("SELECT order_id FROM tickets WHERE ticket_number = %s", (number,)) == [{"order_id": first}]
    check(supplier(api, operation, "confirmed"), 200)
    final = rows_for(second)
    assert final["tickets"][0]["operation_id"] == operation
    assert final["support_cases"][0]["id"] == case and final["support_cases"][0]["state"] == "resolved"
    assert final["orders"][0]["state"] == "ticketed" and final["order_events"][-1]["code"] == "issue_confirmed"


@pytest.mark.parametrize("options", [{}, {"first_label": "B"}, {"same_key": True}, {"rollback": True}])
def test_A8_two_sessions(catalog, empty_db, options):
    evidence = run_scenario(empty_db, ready_order(empty_db), **options)
    assert evidence["stored"]["state"] == "awaiting_payment"
    assert len(evidence["stored"]["keys"]) == 1
    assert evidence["stored"]["payment_events"] == [
        (evidence["second_result"] if options.get("rollback") else evidence["first_result"])["payment_attempt_id"],
    ]


def test_payment_rechecks_expiration_after_waiting_for_order_lock(catalog, empty_db):
    purchase = ready_order(empty_db)
    with connect("owner") as owner:
        expiry = owner.execute("""
            UPDATE holds SET expires_at = clock_timestamp() + interval '2 seconds'
            WHERE order_id = %s RETURNING expires_at
        """, (purchase,)).fetchone()["expires_at"]
    with (connect("owner") as locker, connect("app") as paying,
          connect("owner", autocommit=True) as observer):
        locker.execute("SELECT id FROM orders WHERE id = %s FOR UPDATE", (purchase,))
        paying.execute("SET LOCAL statement_timeout = '8s'")
        with ThreadPoolExecutor(max_workers=1) as executor:
            pending = executor.submit(invoke, paying, purchase, uuid4())
            try:
                wait_for_order_lock(observer, locker, paying, pending)
                assert observer.execute("SELECT clock_timestamp() < %s AS still_valid", (expiry,)).fetchone()["still_valid"]
                observer.execute("SELECT pg_sleep(greatest(extract(epoch FROM %s - clock_timestamp()), 0))", (expiry,))
                locker.commit()
                with pytest.raises(errors.RaiseException, match="HOLD_EXPIRED"):
                    pending.result()
            finally:
                locker.rollback()
                paying.rollback()
    assert read("SELECT * FROM payment_attempts WHERE order_id = %s", (purchase,)) == []
    assert read("SELECT state FROM orders WHERE id = %s", (purchase,)) == [{"state": "ready_to_pay"}]


@pytest.mark.parametrize(
    ("table", "column", "record"), [
        ("flights", "flight_number", "flight_id"),
        ("passengers", "name", "passenger_id"),
    ],
)
def test_order_serializes_concurrent_edits_of_historical_fields(catalog, table, column, record):
    record_id = catalog[record]
    original = read(sql.SQL("SELECT * FROM {} WHERE id = %s").format(sql.Identifier(table)), (record_id,))
    update = sql.SQL("UPDATE {} SET {} = %s WHERE id = %s").format(sql.Identifier(table), sql.Identifier(column))
    with connect("app") as buying, connect("app") as editing, connect("owner", autocommit=True) as observer:
        editing.execute("SET LOCAL statement_timeout = '8s'")
        purchase = buying.execute(
            "SELECT create_order(1, %s, %s, %s) AS result",
            (catalog["passenger_id"], catalog["offer_id"], catalog["offer_version"]),
        ).fetchone()["result"]["order_id"]
        with ThreadPoolExecutor(max_workers=1) as executor:
            pending = executor.submit(editing.execute, update, ("CHANGED", record_id))
            try:
                wait_for_order_lock(observer, buying, editing, pending)
                buying.commit()
                with pytest.raises(errors.RaiseException, match="ENTITY_IN_USE"):
                    pending.result()
            finally:
                buying.rollback()
                editing.rollback()
    assert read(sql.SQL("SELECT * FROM {} WHERE id = %s").format(sql.Identifier(table)), (record_id,)) == original
    assert read("SELECT offer_id FROM order_terms WHERE order_id = %s", (purchase,)) == [{"offer_id": catalog["offer_id"]}]


def test_A9_csv_import_is_atomic(catalog, empty_db):
    assert import_csv(ROOT / "examples" / "offers-valid.csv", empty_db) == 2
    imported = read("""
        SELECT a.fare_code, a.price FROM flight_offers a JOIN flights f ON f.id = a.flight_id
        WHERE f.flight_number = 'CSV900' ORDER BY a.fare_code
    """)
    assert imported == [{"fare_code": "BASIC", "price": Decimal("5100.00")}, {"fare_code": "FLEX", "price": Decimal("7300.50")}]
    with pytest.raises(ImportFailed) as failed:
        import_csv(ROOT / "examples" / "offers-invalid.csv", empty_db)
    assert [line for line, _ in failed.value.errors] == [3, 4]
    assert not read("SELECT * FROM flights WHERE flight_number IN ('CSV901', 'CSV902')")
    with pytest.raises(ImportFailed, match="уже существует"):
        import_csv(ROOT / "examples" / "offers-valid.csv", empty_db)
    assert read("SELECT count(*) FROM flight_offers") == [{"count": 3}]


def test_A9_migrate_populated_v1_to_v2():
    with isolated_database(target="0001") as name:
        with connect("owner", dbname=name) as connection:
            reference_data(connection, 2)
            offer = add_offer(connection, "V100", "SVO", "KZN", datetime.now(timezone.utc) + timedelta(days=2), 5100)
            passenger = connection.execute("SELECT id FROM passengers WHERE customer_id = 1").fetchone()["id"]
            original = connection.execute("SELECT * FROM flight_offers WHERE id = %s", (offer,)).fetchone()
            original_flight = connection.execute("SELECT * FROM flights WHERE id = %s", (original["flight_id"],)).fetchone()
            assert "is_active" not in original
        with connect("app", dbname=name) as connection:
            order_id = connection.execute("SELECT create_order(1, %s, %s, 1) AS result", (passenger, offer)).fetchone()["result"]["order_id"]
            original_snapshot = connection.execute("SELECT * FROM order_terms WHERE order_id = %s", (order_id,)).fetchone()
            original_operation = connection.execute("SELECT * FROM supplier_operations WHERE order_id = %s", (order_id,)).fetchone()
        migrate(name, target="0002")
        migrate(name)
        with connect("app", dbname=name) as connection:
            migrated = connection.execute("SELECT * FROM flight_offers WHERE id = %s", (offer,)).fetchone()
            assert migrated == {**original, "is_active": True}
            assert connection.execute("SELECT * FROM flights WHERE id = %s", (original["flight_id"],)).fetchone() == original_flight
            assert connection.execute("SELECT * FROM order_terms WHERE order_id = %s", (order_id,)).fetchone() == original_snapshot
            assert connection.execute("SELECT * FROM supplier_operations WHERE order_id = %s", (order_id,)).fetchone() == original_operation
            disabled = connection.execute(
                "UPDATE flight_offers SET is_active = false WHERE id = %s RETURNING version, is_active", (offer,),
            ).fetchone()
            assert disabled == {"version": original["version"] + 1, "is_active": False}
        with pytest.raises(errors.RaiseException, match="OFFER_UNAVAILABLE"), connect("app", dbname=name) as connection:
            connection.execute("SELECT create_order(1, %s, %s, %s)", (passenger, offer, disabled["version"]))


def test_A10_permissions_audit_and_freshness(api, catalog, empty_db):
    purchase = order(api, catalog)["order_id"]
    attempt = check(payment(api, purchase), 200)
    assert not check(api.get("/staff/reports/daily-payments", headers=STAFF), 200)["items"]
    payment_id = attempt["payment_attempt_id"]
    check(payment_result(api, payment_id, "confirmed"), 200)
    assert not check(api.get("/staff/reports/daily-payments", headers=STAFF), 200)["items"]
    refreshed_at = refresh(empty_db)
    daily = check(api.get("/staff/reports/daily-payments", headers=STAFF), 200)["items"]
    confirmed_at = read("SELECT result_at FROM payment_attempts WHERE id = %s", (payment_id,))[0]["result_at"]
    assert refreshed_at >= confirmed_at
    assert daily == [{"payment_day": confirmed_at.date().isoformat(), "payment_count": 1, "total_amount": "5100.00"}]

    for table in ("orders", "payment_attempts", "order_terms", "tickets", "order_events", "audit_log"):
        with pytest.raises(errors.InsufficientPrivilege), connect("app") as connection:
            connection.execute(f"DELETE FROM {table} WHERE false")
    with pytest.raises(errors.InsufficientPrivilege), connect("app") as connection:
        connection.execute("INSERT INTO orders (customer_id, passenger_id, state) VALUES (1, 1, 'awaiting_hold')")
    with pytest.raises(errors.InsufficientPrivilege), connect("app") as connection:
        connection.execute("SELECT lock_order(%s)", (purchase,))
    with pytest.raises(errors.InsufficientPrivilege), connect("app") as connection:
        connection.execute("SELECT * FROM audit_log")
    original = rows_for(purchase)
    with connect("owner") as connection:
        connection.execute("UPDATE orders SET state = 'review' WHERE id = %s", (purchase,))
        connection.rollback()
    assert rows_for(purchase) == original

    with connect("owner") as connection:
        disposable = connection.execute("""
            INSERT INTO orders (customer_id, passenger_id, state) VALUES (1, %s, 'awaiting_hold') RETURNING id
        """, (catalog["passenger_id"],)).fetchone()["id"]
        disposable_payment = connection.execute("""
            INSERT INTO payment_attempts (order_id, request_key, provider_payment_id, amount, currency)
            VALUES (%s, %s, 'audit-delete', 1000, 'RUB') RETURNING id
        """, (disposable, uuid4())).fetchone()["id"]
        connection.execute("DELETE FROM payment_attempts WHERE id = %s", (disposable_payment,))
        connection.execute("DELETE FROM orders WHERE id = %s", (disposable,))
    for entity, entity_id in (("orders", disposable), ("payment_attempts", disposable_payment)):
        rows = read("SELECT * FROM audit_log WHERE entity = %s AND entity_id = %s ORDER BY id", (entity, entity_id))
        assert [row["operation"] for row in rows] == ["INSERT", "DELETE"]
        assert rows[0]["previous_values"] is None and rows[1]["new_values"] is None
        assert rows[0]["new_values"] == rows[1]["previous_values"]
    state_updates = [row for row in original["audit_log"] if row["operation"] == "UPDATE"]
    assert {(row["entity"], row["previous_values"]["state"], row["new_values"]["state"]) for row in state_updates} >= {
        ("orders", "awaiting_payment", "paid"),
        ("payment_attempts", "pending", "confirmed"),
    }
    assert all(row["occurred_at"] is not None for row in original["audit_log"])
