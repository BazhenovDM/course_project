from datetime import date, datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends

from app.auth import Buyer
from app.database import connect, query
from app.http import ApiError, RecordId, checked_period, error_responses, page, pagination
from app.models import Iata, OrderInput, OrderState, PaymentInput, Price, ZonedTime
from app.responses import CreatedOrder, ExpiredIssue, OfferSummary, OrderDetail, OrderListItem, Page, PaymentResult, SupplierResult


router = APIRouter(tags=["Покупка"])


@router.get("/offers", summary="Найти предложения на местную дату аэропорта отправления", response_model=Page[OfferSummary])
def offers(
    origin: Iata,
    destination: Iata,
    departure_date: date,
    paging: Annotated[dict, Depends(pagination)],
    max_price: Price | None = None,
    sort: Literal["departure", "price", "-price"] = "departure",
):
    with connect() as connection:
        found = connection.execute(query("q1_offers"), {
            "origin": origin, "destination": destination, "departure_date": departure_date,
            "max_price": max_price, "sort": sort, "as_of": datetime.now(timezone.utc), **paging,
        }).fetchall()
    return page(found, **paging)


@router.post(
    "/orders", status_code=201, summary="Принять тариф и зарегистрировать запрос удержания",
    response_model=CreatedOrder, responses=error_responses(401, 403, 404, 409),
)
def create_order(body: OrderInput, customer: Buyer):
    with connect() as connection:
        result = connection.execute(
            "SELECT create_order(%s, %s, %s, %s) AS result",
            (customer, body.passenger_id, body.offer_id, body.offer_version),
        ).fetchone()["result"]
    return result


@router.get(
    "/orders", summary="Список заказов покупателя",
    response_model=Page[OrderListItem], responses=error_responses(401, 403),
)
def list_orders(
    customer: Buyer,
    paging: Annotated[dict, Depends(pagination)],
    state: OrderState | None = None,
    date_from: ZonedTime | None = None,
    date_to: ZonedTime | None = None,
):
    checked_period(date_from, date_to)
    with connect() as connection:
        rows = connection.execute(query("q2_orders"), {
            "customer_id": customer, "state": state, "date_from": date_from, "date_to": date_to, **paging,
        }).fetchall()
    return page(rows, **paging)


@router.get(
    "/orders/{order_id}", summary="Карточка заказа с принятыми условиями и историей",
    response_model=OrderDetail, responses=error_responses(401, 403, 404),
)
def get_order(order_id: RecordId, customer: Buyer):
    with connect() as connection:
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        order = connection.execute("""
            SELECT summary.*, p.name AS passenger_name, p.birth_date AS passenger_birth_date,
                origin.iata AS origin, destination.iata AS destination, a.code AS airline_code
            FROM v_order_summary summary
            JOIN passengers p ON p.id = summary.passenger_id
            JOIN airports origin ON origin.id = summary.origin_airport_id
            JOIN airports destination ON destination.id = summary.destination_airport_id
            JOIN airlines a ON a.id = summary.airline_id
            WHERE order_id = %s AND summary.customer_id = %s
        """, (order_id, customer)).fetchone()
        if order is None:
            raise ApiError("NOT_FOUND")
        order["payment_attempts"] = connection.execute("""
            SELECT id, request_key, provider_payment_id, state, registered_at, result_at, amount, currency
            FROM payment_attempts WHERE order_id = %s ORDER BY registered_at, id
        """, (order_id,)).fetchall()
        order["history"] = connection.execute("""
            SELECT id, code, occurred_at, basis, supplier_operation_id, payment_attempt_id, support_case_id
            FROM order_events WHERE order_id = %s ORDER BY occurred_at, id
        """, (order_id,)).fetchall()
    return order


@router.post(
    "/orders/{order_id}/payment-attempts", summary="Начать оплату с ключом идемпотентности",
    response_model=PaymentResult, responses=error_responses(401, 403, 404, 409),
)
def start_payment(order_id: RecordId, body: PaymentInput, customer: Buyer):
    with connect() as connection:
        result = connection.execute(
            "SELECT start_payment(%s, %s, %s) AS result", (customer, order_id, body.request_key),
        ).fetchone()["result"]
    return result


@router.post(
    "/orders/{order_id}/issue", summary="Зарегистрировать выпуск или получить существующий запрос",
    response_model=SupplierResult | ExpiredIssue, responses=error_responses(401, 403, 404, 409),
)
def start_issue(order_id: RecordId, customer: Buyer):
    with connect() as connection:
        result = connection.execute(
            "SELECT start_issue(%s, %s) AS result", (customer, order_id),
        ).fetchone()["result"]
    return result
