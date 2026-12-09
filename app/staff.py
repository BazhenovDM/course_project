from datetime import date, datetime, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query

from app.auth import staff
from app.database import connect, query
from app.http import ApiError, RecordId, checked_period, error_responses, page, pagination
from app.models import MAX_BIGINT, CaseReason, ResultInput, SupplierResultInput, ZonedTime
from app.responses import (
    DailyPayments, ExpiringHold, Page, PaymentResult, PurchaseFunnel, RouteRanking,
    RouteSales, SupplierOutcomes, SupplierResult, SupportCaseDetail, SupportCaseItem,
)
from app.simulators import payment_reply, supplier_reply


router = APIRouter(prefix="/staff", dependencies=[Depends(staff)], responses=error_responses(401, 403))
Paging = Annotated[dict, Depends(pagination)]


def report(query_name, paging, **parameters):
    with connect() as connection:
        rows = connection.execute(query(query_name), {**parameters, **paging}).fetchall()
    return page(rows, **paging)


@router.get("/support-cases", tags=["Сверка"], summary="Очередь сверки с фильтрами", response_model=Page[SupportCaseItem])
def list_cases(
    paging: Paging,
    state: Literal["open", "resolved"] = "open",
    reason: CaseReason | None = None,
    date_from: ZonedTime | None = None,
    date_to: ZonedTime | None = None,
):
    checked_period(date_from, date_to)
    return report("q3_support_cases", paging, state=state, reason=reason,
                  date_from=date_from, date_to=date_to, as_of=datetime.now(timezone.utc))


@router.get(
    "/support-cases/{case_id}", tags=["Сверка"], summary="Карточка сверки с исходной операцией и историей",
    response_model=SupportCaseDetail, responses=error_responses(404),
)
def get_case(case_id: RecordId):
    with connect() as connection:
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        case = connection.execute("SELECT * FROM support_cases WHERE id = %s", (case_id,)).fetchone()
        if case is None:
            raise ApiError("NOT_FOUND")
        case["order"] = connection.execute(
            "SELECT * FROM v_order_summary WHERE order_id = %s", (case["order_id"],),
        ).fetchone()
        case["supplier_operation"] = connection.execute(
            "SELECT * FROM supplier_operations WHERE id = %s", (case["supplier_operation_id"],),
        ).fetchone()
        case["payment_attempt"] = connection.execute(
            "SELECT * FROM payment_attempts WHERE id = %s", (case["payment_attempt_id"],),
        ).fetchone()
        case["history"] = connection.execute("""
            SELECT * FROM order_events WHERE order_id = %s ORDER BY occurred_at, id
        """, (case["order_id"],)).fetchall()
    return case


@router.post(
    "/simulate/supplier-operations/{operation_id}/result", tags=["Имитаторы"], summary="Применить ответ поставщика",
    response_model=SupplierResult, responses=error_responses(404, 409),
)
def simulate_supplier(operation_id: RecordId, body: SupplierResultInput):
    with connect() as connection:
        result = supplier_reply(connection, operation_id, body.outcome, body.reason)
    return result


@router.post(
    "/simulate/payment-attempts/{attempt_id}/result", tags=["Имитаторы"], summary="Применить ответ оплаты",
    response_model=PaymentResult, responses=error_responses(404, 409),
)
def simulate_payment(attempt_id: RecordId, body: ResultInput):
    with connect() as connection:
        result = payment_reply(connection, attempt_id, body.outcome)
    return result


@router.get(
    "/reports/expiring-holds", tags=["Отчёты"], summary="Q4. Неоплаченные удержания с близким сроком",
    response_model=Page[ExpiringHold],
)
def expiring_holds(as_of: ZonedTime, minutes: Annotated[int, Query(gt=0, le=2**31 - 1)], paging: Paging):
    return report("q4_expiring_holds", paging, as_of=as_of, minutes=minutes)


@router.get("/reports/route-sales", tags=["Отчёты"], summary="Q5. Продажи по маршрутам", response_model=Page[RouteSales])
def route_sales(date_from: ZonedTime, date_to: ZonedTime, paging: Paging,
                min_sales: Annotated[int, Query(ge=1, le=MAX_BIGINT)] = 1):
    checked_period(date_from, date_to)
    return report("q5_route_sales", paging, date_from=date_from, date_to=date_to, min_sales=min_sales)


@router.get("/reports/purchase-funnel", tags=["Отчёты"], summary="Q6. Конверсия покупки по UTC-дням", response_model=Page[PurchaseFunnel])
def purchase_funnel(date_from: date, date_to: date, paging: Paging):
    checked_period(date_from, date_to)
    return report("q6_purchase_funnel", paging, date_from=date_from, date_to=date_to)


@router.get(
    "/reports/monthly-route-ranking", tags=["Отчёты"], summary="Q7. Рейтинг маршрутов по месяцам выпуска",
    response_model=Page[RouteRanking],
)
def monthly_route_ranking(date_from: date, date_to: date, paging: Paging):
    checked_period(date_from, date_to)
    return report("q7_monthly_route_ranking", paging, date_from=date_from, date_to=date_to)


@router.get("/reports/supplier-outcomes", tags=["Отчёты"], summary="Q8. Результаты операций поставщика", response_model=Page[SupplierOutcomes])
def supplier_outcomes(date_from: date, date_to: date, paging: Paging):
    checked_period(date_from, date_to)
    return report("q8_supplier_outcomes", paging, date_from=date_from, date_to=date_to)


@router.get(
    "/reports/daily-payments", tags=["Отчёты"], summary="Материализованная сводка подтверждений оплаты",
    response_model=Page[DailyPayments],
)
def daily_payments(paging: Paging, date_from: date | None = None, date_to: date | None = None):
    checked_period(date_from, date_to)
    with connect() as connection:
        rows = connection.execute("""
            SELECT * FROM mv_daily_payments
            WHERE (%(date_from)s::date IS NULL OR payment_day >= %(date_from)s)
              AND (%(date_to)s::date IS NULL OR payment_day < %(date_to)s)
            ORDER BY payment_day LIMIT %(limit)s OFFSET %(offset)s
        """, {"date_from": date_from, "date_to": date_to, **paging}).fetchall()
    return page(rows, **paging)
