import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


def parse_price(value):
    if not isinstance(value, (str, Decimal)):
        raise ValueError("Цена передаётся десятичной строкой")
    if isinstance(value, str) and not re.fullmatch(r"[0-9]+(?:[.][0-9]{1,2})?", value):
        raise ValueError("Цена должна содержать не более двух знаков после точки")
    try:
        price = Decimal(value)
    except InvalidOperation as error:
        raise ValueError("Некорректная цена") from error
    if not price.is_finite() or not 0 < price <= Decimal("9999999999.99") or price.as_tuple().exponent < -2:
        raise ValueError("Цена должна быть положительной и помещаться в numeric(12,2)")
    return price


def parse_zoned_time(value):
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError as error:
            raise ValueError("Укажите дату и время ISO 8601 с часовым поясом") from error
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Укажите дату и время ISO 8601 с часовым поясом")
    return value


Price = Annotated[Decimal, BeforeValidator(parse_price, json_schema_input_type=str)]
ZonedTime = Annotated[AwareDatetime, BeforeValidator(parse_zoned_time)]
MAX_BIGINT = 2**63 - 1
Identifier = Annotated[int, Field(gt=0, le=MAX_BIGINT)]
Iata = Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
AirlineCode = Annotated[str, StringConstraints(pattern=r"^[A-Z0-9]{2,3}$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)]
Terms = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
Email = Annotated[str, StringConstraints(
    strip_whitespace=True, to_lower=True, max_length=254, pattern=r"^[^@\s]+@[^@\s]+[.][^@\s]+$",
)]
Currency = Literal["RUB"]
Outcome = Literal["confirmed", "declined", "unknown"]
OrderState = Literal[
    "awaiting_hold", "ready_to_pay", "awaiting_payment", "paid", "awaiting_issue",
    "ticketed", "hold_rejected", "review", "hold_expired",
]
CaseReason = Literal["hold_unknown", "payment_unknown", "issue_unknown", "issue_declined", "paid_hold_expired"]


class AirportInput(InputModel):
    iata: Iata
    name: Name
    city: Name
    time_zone: Name


class AirlineInput(InputModel):
    code: AirlineCode
    name: Name


class FlightInput(InputModel):
    airline_id: Identifier
    flight_number: Code
    origin_airport_id: Identifier
    destination_airport_id: Identifier
    departure_at: ZonedTime
    arrival_at: ZonedTime


class OfferChanges(InputModel):
    price: Price
    currency: Currency = "RUB"
    fare_terms: Terms
    is_active: bool = True


class OfferInput(OfferChanges):
    flight_id: Identifier
    fare_code: Code


class CustomerInput(InputModel):
    name: Name
    email: Email


class PassengerInput(InputModel):
    name: Name
    birth_date: date


class OrderInput(InputModel):
    offer_id: Identifier
    offer_version: Identifier
    passenger_id: Identifier


class PaymentInput(InputModel):
    request_key: UUID


class ResultInput(InputModel):
    outcome: Outcome


class SupplierResultInput(ResultInput):
    reason: Name | None = None
