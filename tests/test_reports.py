from datetime import timedelta

from app.database import connect
from scripts.refresh_payments import refresh
from scripts.seed import analytics
from tests.helpers import STAFF, check, order, paid, read, supplier


def test_controlled_reports_q5_q6_q7_q8_and_materialized(api, empty_db):
    with connect("owner") as connection:
        analytics(connection)
    utc_range = {"date_from": "2025-01-10", "date_to": "2025-01-13"}
    timestamps = {key: value + "T00:00:00Z" for key, value in utc_range.items()}
    path = "/staff/reports/"

    def run(report, **params):
        return check(api.get(path + report, headers=STAFF, params=params), 200)["items"]

    sales = run("route-sales", **timestamps)
    assert sales == [
        {"origin": "SVO", "destination": "KZN", "ticket_count": 2, "total_amount": "2300.00"},
        {"origin": "SVO", "destination": "LED", "ticket_count": 1, "total_amount": "2000.00"},
    ]
    assert run("route-sales", **timestamps, min_sales=2) == sales[:1]
    funnel = run("purchase-funnel", **utc_range)
    assert [(row["order_count"], row["payment_count"], row["ticket_count"]) for row in funnel] == [
        (3, 2, 1), (0, 0, 0), (2, 2, 2),
    ]
    assert [row["ticket_change"] for row in funnel] == [None, -1, 2]
    assert [row["order_to_payment"] for row in funnel] == ["0.666667", None, "1.000000"]
    assert [row["order_to_ticket"] for row in funnel] == ["0.333333", None, "1.000000"]
    assert run("purchase-funnel", **utc_range, limit=1, offset=1)[0]["ticket_change"] == -1

    ranking = run("monthly-route-ranking", **utc_range)
    assert [(row["destination"], row["route_rank"], row["ticket_share"], row["total_amount"]) for row in ranking] == [
        ("KZN", 1, "0.666667", "2300.00"), ("LED", 2, "0.333333", "2000.00"),
    ]
    outcomes = run("supplier-outcomes", **utc_range)
    assert [(row["kind"], row["confirmed_count"], row["average_result_time"]) for row in outcomes] == [
        ("hold", 5, 60.0), ("issue", 3, 60.0),
    ]
    assert not run("daily-payments", **utc_range)
    refresh(empty_db)
    assert run("daily-payments", **utc_range) == [
        {"payment_day": "2025-01-10", "payment_count": 2, "total_amount": "2400.00"},
        {"payment_day": "2025-01-12", "payment_count": 2, "total_amount": "3300.00"},
    ]

    seeded = read("SELECT operation_id, ticket_number FROM tickets ORDER BY order_id LIMIT 1")[0]
    assert check(supplier(api, seeded["operation_id"], "confirmed"), 200)["ticket_number"] == seeded["ticket_number"]


def test_q4_time_of_confirmation_and_window_edges(api, catalog):
    first = order(api, catalog)["order_id"]
    paid(api, first)
    second = order(api, catalog)["order_id"]
    holds = read("SELECT * FROM holds ORDER BY order_id")
    as_of = holds[0]["confirmed_at"] + timedelta(seconds=1)
    confirmation = read("SELECT result_at FROM payment_attempts WHERE order_id = %s", (first,))[0]["result_at"]

    def expiring(moment, minutes=30):
        result = check(api.get("/staff/reports/expiring-holds", headers=STAFF, params={
            "as_of": moment.isoformat(), "minutes": minutes,
        }), 200)
        return [row["order_id"] for row in result["items"]]

    assert expiring(holds[0]["confirmed_at"] - timedelta(microseconds=1)) == []
    assert first in expiring(confirmation - timedelta(microseconds=1))
    assert first not in expiring(confirmation)
    assert expiring(max(as_of, holds[1]["confirmed_at"]), minutes=1) == []
    assert expiring(holds[1]["expires_at"] - timedelta(minutes=5), minutes=5) == [second]
    assert not expiring(holds[1]["expires_at"])
