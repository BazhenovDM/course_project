from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from psycopg import errors

from app.database import connect
from scripts.seed import add_offer
from tests.helpers import (
    BUYER, OTHER, STAFF, body_for, check, expire_hold, issue, order, paid, payment, payment_result, read, supplier,
)


def test_openapi_documents_response_bodies_and_error_envelope(api):
    schema = check(api.get("/openapi.json"), 200)
    paths = schema["paths"]
    models = schema["components"]["schemas"]
    for path, operations in paths.items():
        if path == "/health":
            continue
        for operation in operations.values():
            response = operation["responses"].get("200", operation["responses"].get("201"))
            if response:
                body = response["content"]["application/json"]["schema"]
                assert "$ref" in body or "anyOf" in body, operation["operationId"]
            problem = operation["responses"]["422"]["content"]["application/json"]["schema"]
            assert problem["$ref"].endswith("/ErrorResponse")

    tariff = models["OfferSummary"]["properties"]
    assert tariff["price"]["type"] == "string"
    assert tariff["departure_at"]["format"] == "date-time"
    issue_result = paths["/orders/{order_id}/issue"]["post"]["responses"]["200"]["content"]["application/json"]["schema"]
    assert {schema["$ref"].rsplit("/", 1)[-1] for schema in issue_result["anyOf"]} == {"SupplierResult", "ExpiredIssue"}
    assert set(models["ErrorResponse"]["required"]) == {"code", "message"}


def test_A1_catalog_crud_pagination_and_used_flight(api, catalog):
    airport = check(api.post("/staff/airports", headers=STAFF, json={
        "iata": "TST", "name": "Учебный", "city": "Город", "time_zone": "Europe/Moscow",
    }), 201)
    airport_path = f"/staff/airports/{airport['id']}"
    assert check(api.get(airport_path, headers=STAFF), 200)["iata"] == "TST"
    assert check(api.patch(airport_path, headers=STAFF, json={"name": "Новый"}), 200)["name"] == "Новый"
    assert check(api.patch(airport_path, headers=STAFF, json={"time_zone": "Wrong/Zone"}), 422)["code"] == "INVALID_TIME_ZONE"
    for index in range(2):
        data = {"code": f"T{index}", "name": "Одинаковое имя"}
        check(api.post("/staff/airlines", headers=STAFF, json=data), 201)
    pages = [check(api.get("/staff/airlines", headers=STAFF, params={
        "q": "Одинаковое", "sort": "name", "limit": 1, "offset": offset,
    }), 200) for offset in range(2)]
    assert [page["items"][0]["code"] for page in pages] == ["T0", "T1"]
    assert check(api.get("/staff/airlines?limit=101", headers=STAFF), 422)["code"] == "INVALID_FIELDS"

    new_flight = check(api.post("/staff/flights", headers=STAFF, json={
        "airline_id": pages[0]["items"][0]["id"], "flight_number": "TEST-FLIGHT",
        "origin_airport_id": airport["id"], "destination_airport_id": read("SELECT id FROM airports WHERE iata='KZN'")[0]["id"],
        "departure_at": catalog["departure"].isoformat(), "arrival_at": (catalog["departure"] + timedelta(hours=2)).isoformat(),
    }), 201)["id"]
    offer = check(api.post("/staff/offers", headers=STAFF, json={
        "flight_id": new_flight, "fare_code": "FLEX", "price": "2500.00", "fare_terms": "Багаж",
    }), 201)
    new_route = f"/staff/offers/{offer['id']}"
    assert check(api.get(new_route, headers=STAFF), 200)["price"] == "2500.00"
    inactive = check(api.patch(new_route, headers=STAFF, json={"is_active": False}), 200)
    assert inactive["version"] == 2 and not inactive["is_active"]
    assert check(api.patch(new_route, headers=STAFF, json={"is_active": False}), 200)["version"] == 2
    assert api.delete(new_route, headers=STAFF).status_code == 204
    assert api.delete(f"/staff/flights/{new_flight}", headers=STAFF).status_code == 204
    assert api.delete(airport_path, headers=STAFF).status_code == 204
    assert not read("SELECT * FROM flight_offers WHERE id = %s", (offer["id"],))

    order(api, catalog, hold=False)
    used_route = f"/staff/flights/{catalog['flight_id']}"
    assert check(api.delete(used_route, headers=STAFF), 409)["code"] == "ENTITY_IN_USE"
    assert check(api.patch(used_route, headers=STAFF, json={"flight_number": "RENUMBER"}), 409)["code"] == "ENTITY_IN_USE"
    assert check(api.patch(f"/passengers/{catalog['passenger_id']}", headers=BUYER,
                           json={"name": "Другое имя"}), 409)["code"] == "ENTITY_IN_USE"


def test_A2_ownership_bad_input_and_database_guards(api, catalog):
    purchase = order(api, catalog, hold=False)["order_id"]
    assert api.get(f"/orders/{purchase}").status_code == 401
    assert api.get(f"/orders/{purchase}", headers=OTHER).status_code == 404
    assert api.get(f"/orders/{purchase}", headers=STAFF).status_code == 403
    assert api.get("/orders/99999999999999999999", headers=BUYER).status_code == 422
    assert api.post("/orders", headers=BUYER, json={**body_for(catalog), "offer_version": 0}).status_code == 422
    assert not check(api.get("/orders", headers=OTHER), 200)["items"]
    assert check(api.post("/orders", headers=BUYER, json={
        **body_for(catalog), "passenger_id": catalog["foreign_passenger_id"],
    }), 404)["code"] == "PASSENGER_NOT_FOUND"
    assert api.get(f"/passengers/{catalog['foreign_passenger_id']}", headers=BUYER).status_code == 404
    assert api.get("/staff/airports", headers=BUYER).status_code == 403
    assert api.patch(f"/staff/offers/{catalog['offer_id']}", headers=STAFF, json={"price": "1.001"}).status_code == 422
    assert api.patch(f"/staff/offers/{catalog['offer_id']}", headers=STAFF, json={"price": "-1.00"}).status_code == 422
    route = read("SELECT * FROM flights WHERE id = %s", (catalog["flight_id"],))[0]
    flight = {key: value for key, value in route.items() if key != "id"}
    flight["departure_at"] = route["departure_at"].isoformat()
    flight["arrival_at"] = route["arrival_at"].isoformat()
    assert api.post("/staff/flights", headers=STAFF, json={
        **flight, "flight_number": "BAD", "destination_airport_id": route["origin_airport_id"],
    }).status_code == 422
    assert api.post("/staff/flights", headers=STAFF, json={
        **flight, "flight_number": "BAD", "arrival_at": flight["departure_at"],
    }).status_code == 422
    assert api.post("/staff/flights", headers=STAFF, json={
        **flight, "flight_number": "BAD", "departure_at": 1760000000,
    }).status_code == 422
    assert api.get("/orders", headers=BUYER, params={"date_from": "2026-01-01T10:00:00"}).status_code == 422

    with pytest.raises(errors.ForeignKeyViolation), connect("owner") as connection:
        connection.execute("INSERT INTO orders (customer_id, passenger_id, state) VALUES (1, %s, 'awaiting_hold')",
                           (catalog["foreign_passenger_id"],))
    with pytest.raises(errors.CheckViolation), connect("app") as connection:
        connection.execute("""
            INSERT INTO flight_offers (flight_id, fare_code, price, fare_terms)
            VALUES (%s, 'INVALID', 'NaN', 'Условия')
        """, (catalog["flight_id"],))
    assert read("SELECT count(*) FROM orders") == [{"count": 1}]
    assert read("SELECT price FROM order_terms WHERE order_id = %s", (purchase,)) == [{"price": Decimal("5100")}]


def test_A3_search_stale_version_and_price_snapshot(api, catalog):
    local_date = catalog["departure"].astimezone(ZoneInfo("Europe/Moscow")).date()
    listing = check(api.get("/offers", params={
        "origin": "SVO", "destination": "KZN", "departure_date": str(local_date), "max_price": "5100",
    }), 200)
    assert listing["items"][0]["offer_version"] == 1
    assert listing["items"][0]["price"] == "5100.00"
    path = f"/staff/offers/{catalog['offer_id']}"
    changed = check(api.patch(path, headers=STAFF, json={"price": "7100", "fare_terms": "С багажом"}), 200)
    conflict = check(api.post("/orders", headers=BUYER, json=body_for(catalog)), 409)
    assert conflict["code"] == "OFFER_CHANGED" and conflict["details"]["offer_version"] == changed["version"]
    assert read("SELECT count(*) FROM orders") == [{"count": 0}]
    confirmed = order(api, {**catalog, "offer_version": changed["version"]})
    check(api.patch(path, headers=STAFF, json={"price": "7200", "fare_terms": "Новые условия"}), 200)
    detail = check(api.get(f"/orders/{confirmed['order_id']}", headers=BUYER), 200)
    assert (detail["price"], detail["fare_terms"], detail["state"]) == ("7100.00", "С багажом", "ready_to_pay")
    assert read("SELECT count(*) FROM order_terms") == [{"count": 1}]


def test_search_uses_local_midnights(api, catalog):
    zone = ZoneInfo("Asia/Novosibirsk")
    day = datetime.now(zone).date() + timedelta(days=3)
    beginning = datetime.combine(day, time(), zone)
    with connect("owner") as connection:
        for index, moment in enumerate((
            beginning - timedelta(seconds=1), beginning, beginning + timedelta(hours=23, minutes=59),
            beginning + timedelta(days=1),
        )):
            add_offer(connection, f"UTC{index}", "OVB", "LED", moment, 1000)
    response = check(api.get("/offers", params={"origin": "OVB", "destination": "LED", "departure_date": day}), 200)
    assert [offer["flight_number"] for offer in response["items"]] == ["UTC1", "UTC2"]


def test_A4_failure_retry_and_result_validation(api, catalog):
    purchase = order(api, catalog)["order_id"]
    old_key = uuid4()
    previous = check(payment(api, purchase, old_key), 200)
    assert check(payment(api, purchase), 409)["code"] == "PAYMENT_ALREADY_STARTED"
    assert check(payment_result(api, previous["payment_attempt_id"], "declined"), 200)["order_state"] == "ready_to_pay"
    assert check(payment(api, purchase, old_key), 200)["payment_attempt_id"] == previous["payment_attempt_id"]
    attempt = check(payment(api, purchase), 200)
    for reference, amount, currency in (
        (attempt["provider_payment_id"], Decimal("5099.99"), "RUB"),
        ("wrong-reference", Decimal("5100.00"), "RUB"),
        (attempt["provider_payment_id"], Decimal("5100.00"), "USD"),
    ):
        with pytest.raises(errors.RaiseException, match="RESULT_MISMATCH"), connect("app") as connection:
            connection.execute("SELECT apply_payment_result(%s, 'confirmed', %s, %s, %s)",
                               (attempt["payment_attempt_id"], reference, amount, currency))
    assert read("SELECT state FROM payment_attempts WHERE order_id = %s ORDER BY id", (purchase,)) == [
        {"state": "declined"}, {"state": "pending"},
    ]
    assert check(payment_result(api, attempt["payment_attempt_id"], "confirmed"), 200)["order_state"] == "paid"
    expire_hold(purchase)
    expired = check(issue(api, purchase), 200)
    assert expired["reason"] == "paid_hold_expired"
    assert check(issue(api, purchase), 200) == expired
    assert not read("SELECT * FROM supplier_operations WHERE order_id = %s AND kind = 'issue'", (purchase,))
    assert len(read("SELECT * FROM support_cases WHERE order_id = %s", (purchase,))) == 1


def test_A4_expired_hold_and_late_payment(api, catalog):
    purchase = order(api, catalog)["order_id"]
    expired_at = expire_hold(purchase)
    assert read("SELECT hold_is_current(%s, %s) AS active", (purchase, expired_at)) == [{"active": False}]
    assert check(api.get(f"/orders/{purchase}", headers=BUYER), 200)["state"] == "hold_expired"
    assert check(payment(api, purchase), 409)["code"] == "HOLD_EXPIRED"
    assert not read("SELECT * FROM payment_attempts WHERE order_id = %s", (purchase,))

    purchase = order(api, catalog)["order_id"]
    attempt = check(payment(api, purchase), 200)["payment_attempt_id"]
    initial_case = check(payment_result(api, attempt, "unknown"), 200)["support_case_id"]
    assert check(payment(api, purchase), 409)["code"] == "PAYMENT_ALREADY_STARTED"
    expire_hold(purchase)
    result = check(payment_result(api, attempt, "confirmed"), 200)
    assert result["order_state"] == "review"
    cases = read("SELECT id, reason, state FROM support_cases WHERE order_id = %s ORDER BY id", (purchase,))
    assert cases == [
        {"id": initial_case, "reason": "payment_unknown", "state": "resolved"},
        {"id": result["support_case_id"], "reason": "paid_hold_expired", "state": "open"},
    ]
    assert check(api.get(f"/orders/{purchase}", headers=BUYER), 200)["is_paid"]


def test_A5_ticket_requires_payment_and_exact_repeat_is_idempotent(api, catalog):
    created = order(api, catalog)
    purchase = created["order_id"]
    assert check(issue(api, purchase), 409)["code"] == "PAYMENT_REQUIRED"
    with pytest.raises(errors.RaiseException, match="TICKET_PREREQUISITES"), connect("owner") as connection:
        connection.execute("INSERT INTO tickets (order_id, operation_id, ticket_number) VALUES (%s, %s, 'INVALID')",
                           (purchase, created["operation_id"]))
    assert not read("SELECT * FROM tickets WHERE order_id = %s", (purchase,))
    paid(api, purchase)
    operation = check(issue(api, purchase), 200)["operation_id"]
    first = check(supplier(api, operation, "confirmed"), 200)
    history = read("SELECT * FROM order_events WHERE order_id = %s ORDER BY id", (purchase,))
    assert check(supplier(api, operation, "confirmed"), 200) == first
    assert check(supplier(api, operation, "declined"), 409)["code"] == "RESULT_CONFLICT"
    assert read("SELECT * FROM order_events WHERE order_id = %s ORDER BY id", (purchase,)) == history
    assert read("SELECT ticket_number FROM tickets WHERE order_id = %s", (purchase,)) == [{"ticket_number": first["ticket_number"]}]
    check(api.patch(f"/staff/offers/{catalog['offer_id']}", headers=STAFF, json={"price": "9400"}), 200)
    detail = check(api.get(f"/orders/{purchase}", headers=BUYER), 200)
    assert detail["state"] == "ticketed" and detail["price"] == "5100.00" and detail["is_paid"]


def test_A6_same_issue_is_reconciled_after_hold_expiration(api, catalog):
    purchase = order(api, catalog)["order_id"]
    paid(api, purchase)
    operation = check(issue(api, purchase), 200)["operation_id"]
    case_id = check(supplier(api, operation, "unknown"), 200)["support_case_id"]
    case = check(api.get(f"/staff/support-cases/{case_id}", headers=STAFF), 200)
    assert case["supplier_operation"]["id"] == operation and case["state"] == "open" and case["order"]["is_paid"]
    assert check(api.get("/staff/support-cases?reason=issue_unknown", headers=STAFF), 200)["items"][0]["id"] == case_id
    expire_hold(purchase)
    assert check(issue(api, purchase), 200)["operation_id"] == operation
    assert not read("SELECT * FROM tickets WHERE order_id = %s", (purchase,))
    issued = check(supplier(api, operation, "confirmed"), 200)
    assert issued["order_state"] == "ticketed"
    assert check(issue(api, purchase), 200)["operation_id"] == operation
    case = check(api.get(f"/staff/support-cases/{case_id}", headers=STAFF), 200)
    assert case["state"] == "resolved" and issued["ticket_number"] in case["resolution"]
    assert case["history"][-1]["support_case_id"] == case_id
    assert check(api.get("/staff/support-cases?state=resolved", headers=STAFF), 200)["items"][0]["id"] == case_id
    assert len(read("SELECT * FROM supplier_operations WHERE order_id = %s AND kind = 'issue'", (purchase,))) == 1
    assert len(read("SELECT * FROM tickets WHERE order_id = %s", (purchase,))) == 1


def test_other_unknown_outcomes_and_declined_issue(api, catalog):
    created = order(api, catalog, hold=False)
    purchase, hold = created["order_id"], created["operation_id"]
    case = check(supplier(api, hold, "unknown"), 200)["support_case_id"]
    assert check(supplier(api, hold, "unknown"), 200)["support_case_id"] == case
    assert check(supplier(api, hold, "confirmed"), 200)["order_state"] == "ready_to_pay"
    assert read("SELECT state FROM support_cases WHERE id = %s", (case,)) == [{"state": "resolved"}]
    attempt = check(payment(api, purchase), 200)["payment_attempt_id"]
    case = check(payment_result(api, attempt, "unknown"), 200)["support_case_id"]
    assert check(payment_result(api, attempt, "declined"), 200)["order_state"] == "ready_to_pay"
    assert read("SELECT state FROM support_cases WHERE id = %s", (case,)) == [{"state": "resolved"}]
    paid(api, purchase)
    operation = check(issue(api, purchase), 200)["operation_id"]
    case = check(supplier(api, operation, "unknown"), 200)["support_case_id"]
    assert check(supplier(api, operation, "declined", reason="Отказ"), 200)["support_case_id"] == case
    assert read("SELECT reason, state FROM support_cases WHERE id = %s", (case,)) == [
        {"reason": "issue_declined", "state": "open"},
    ]
    assert check(supplier(api, operation, "declined", reason="Другая причина"), 409)["code"] == "RESULT_CONFLICT"
