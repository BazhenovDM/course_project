from datetime import date, timedelta
from decimal import Decimal
from typing import Annotated, Any, Generic, Literal, TypeVar
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, PlainSerializer

from app.models import CaseReason, Currency, Iata, Identifier, OrderState, Outcome


Item = TypeVar("Item")
OperationState = Literal["pending"] | Outcome
OperationKind = Literal["hold", "issue"]
CaseState = Literal["open", "resolved"]
Seconds = Annotated[timedelta, PlainSerializer(timedelta.total_seconds, return_type=float, when_used="json")]


class OutputModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Page(OutputModel, Generic[Item]):
    items: list[Item]
    limit: int
    offset: int


class ErrorResponse(OutputModel):
    code: str
    message: str
    details: dict[str, Any] | list[dict[str, str]] | None = None


class OfferSummary(OutputModel):
    offer_id: Identifier
    offer_version: int
    fare_code: str
    price: Decimal
    currency: Currency
    fare_terms: str
    flight_id: Identifier
    flight_number: str
    departure_at: AwareDatetime
    arrival_at: AwareDatetime
    origin: Iata
    destination: Iata
    airline_code: str
    airline_name: str


class CreatedOrder(OutputModel):
    order_id: Identifier
    operation_id: Identifier
    state: Literal["awaiting_hold"]


class OrderSummary(OutputModel):
    order_id: Identifier
    customer_id: Identifier
    passenger_id: Identifier
    stored_state: OrderState
    state: OrderState
    created_at: AwareDatetime
    offer_id: Identifier
    offer_version: int
    price: Decimal
    currency: Currency
    fare_terms: str
    accepted_at: AwareDatetime
    flight_id: Identifier
    flight_number: str
    departure_at: AwareDatetime
    arrival_at: AwareDatetime
    origin_airport_id: Identifier
    destination_airport_id: Identifier
    airline_id: Identifier
    fare_code: str
    hold_operation_id: Identifier | None
    hold_number: str | None
    hold_confirmed_at: AwareDatetime | None
    expires_at: AwareDatetime | None
    ticket_number: str | None
    ticketed_at: AwareDatetime | None
    is_paid: bool
    support_case_id: Identifier | None
    support_reason: CaseReason | None


class OrderListItem(OrderSummary):
    latest_payment_attempt_id: Identifier | None
    latest_payment_state: OperationState | None
    latest_payment_registered_at: AwareDatetime | None
    latest_payment_amount: Decimal | None


class PaymentAttempt(OutputModel):
    id: Identifier
    request_key: UUID
    provider_payment_id: str
    state: OperationState
    registered_at: AwareDatetime
    result_at: AwareDatetime | None
    amount: Decimal
    currency: Currency


class OrderEvent(OutputModel):
    id: Identifier
    code: str
    occurred_at: AwareDatetime
    basis: str
    supplier_operation_id: Identifier | None
    payment_attempt_id: Identifier | None
    support_case_id: Identifier | None


class OrderDetail(OrderSummary):
    passenger_name: str
    passenger_birth_date: date
    origin: Iata
    destination: Iata
    airline_code: str
    payment_attempts: list[PaymentAttempt]
    history: list[OrderEvent]


class PaymentResult(OutputModel):
    payment_attempt_id: Identifier
    order_id: Identifier
    request_key: UUID
    provider_payment_id: str
    state: OperationState
    order_state: OrderState
    amount: Decimal
    currency: Currency
    support_case_id: Identifier | None


class SupplierResult(OutputModel):
    operation_id: Identifier
    order_id: Identifier
    kind: OperationKind
    state: OperationState
    order_state: OrderState
    confirmation_ref: str | None
    decline_reason: str | None
    expires_at: AwareDatetime | None
    ticket_number: str | None
    support_case_id: Identifier | None


class ExpiredIssue(OutputModel):
    order_id: Identifier
    operation_id: None
    order_state: Literal["review"]
    support_case_id: Identifier
    reason: Literal["paid_hold_expired"]


class SupportCase(OutputModel):
    id: Identifier
    order_id: Identifier
    reason: CaseReason
    state: CaseState
    opened_at: AwareDatetime
    resolved_at: AwareDatetime | None
    resolution: str | None
    supplier_operation_id: Identifier | None
    payment_attempt_id: Identifier | None


class SupportCaseItem(SupportCase):
    source_type: OperationKind | Literal["payment"] | None
    source_state: OperationState | None
    age: Seconds = Field(description="Возраст обращения в секундах")


class SupplierOperation(OutputModel):
    id: Identifier
    order_id: Identifier
    kind: OperationKind
    state: OperationState
    registered_at: AwareDatetime
    result_at: AwareDatetime | None
    confirmation_ref: str | None
    decline_reason: str | None


class CasePaymentAttempt(PaymentAttempt):
    order_id: Identifier


class CaseOrderEvent(OrderEvent):
    order_id: Identifier


class SupportCaseDetail(SupportCase):
    order: OrderSummary
    supplier_operation: SupplierOperation | None
    payment_attempt: CasePaymentAttempt | None
    history: list[CaseOrderEvent]


class ExpiringHold(OutputModel):
    order_id: Identifier
    customer_id: Identifier
    hold_number: str
    confirmed_at: AwareDatetime
    expires_at: AwareDatetime


class RouteSales(OutputModel):
    origin: Iata
    destination: Iata
    ticket_count: int
    total_amount: Decimal


class PurchaseFunnel(OutputModel):
    day: date
    order_count: int
    payment_count: int
    ticket_count: int
    order_to_payment: Decimal | None
    order_to_ticket: Decimal | None
    ticket_change: int | None


class RouteRanking(RouteSales):
    month: date
    route_rank: int
    ticket_share: Decimal


class SupplierOutcomes(OutputModel):
    kind: OperationKind
    operation_count: int
    confirmed_count: int
    declined_count: int
    unknown_count: int
    pending_count: int
    average_result_time: Seconds | None = Field(description="Среднее время ответа в секундах")


class DailyPayments(OutputModel):
    payment_day: date
    payment_count: int
    total_amount: Decimal
