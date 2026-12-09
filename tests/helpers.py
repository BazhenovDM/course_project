from datetime import datetime, timedelta, timezone
from uuid import uuid4

from app.database import connect


BUYER = {"Authorization": "Bearer test-buyer-1"}
OTHER = {"Authorization": "Bearer test-buyer-2"}
STAFF = {"Authorization": "Bearer test-staff-token"}


def body_for(catalog):
    return {key: catalog[key] for key in ("offer_id", "offer_version", "passenger_id")}


def check(response, status):
    assert response.status_code == status, response.text
    return response.json()


def order(api, catalog, hold=True):
    created = check(api.post("/orders", json=body_for(catalog), headers=BUYER), 201)
    if hold:
        check(supplier(api, created["operation_id"], "confirmed"), 200)
    return created


def supplier(api, operation, outcome, **extra):
    return api.post(f"/staff/simulate/supplier-operations/{operation}/result",
                    json={"outcome": outcome, **extra}, headers=STAFF)


def payment(api, purchase, key=None):
    return api.post(f"/orders/{purchase}/payment-attempts", json={"request_key": str(key or uuid4())}, headers=BUYER)


def payment_result(api, attempt, outcome):
    return api.post(f"/staff/simulate/payment-attempts/{attempt}/result", json={"outcome": outcome}, headers=STAFF)


def paid(api, purchase):
    attempt = check(payment(api, purchase), 200)["payment_attempt_id"]
    check(payment_result(api, attempt, "confirmed"), 200)
    return attempt


def issue(api, purchase):
    return api.post(f"/orders/{purchase}/issue", headers=BUYER)


def read(sql, arguments=()):
    with connect("owner") as connection:
        return connection.execute(sql, arguments).fetchall()


def expire_hold(purchase):
    expired_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    confirmed_at = expired_at - timedelta(minutes=15)
    with connect("owner") as connection:
        connection.execute("""
            UPDATE supplier_operations SET result_at = %s, registered_at = %s
            WHERE order_id = %s AND kind = 'hold'
        """, (confirmed_at, confirmed_at - timedelta(seconds=1), purchase))
        connection.execute("UPDATE holds SET confirmed_at = %s, expires_at = %s WHERE order_id = %s",
                           (confirmed_at, expired_at, purchase))
        connection.execute("""
            UPDATE supplier_operations SET registered_at = %s
            WHERE order_id = %s AND kind = 'issue' AND state IN ('pending', 'unknown')
        """, (expired_at - timedelta(seconds=1), purchase))
    return expired_at
