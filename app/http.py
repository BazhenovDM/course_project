from typing import Annotated

import psycopg
from fastapi import Path, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.models import MAX_BIGINT
from app.responses import ErrorResponse


MESSAGES = {
    "NOT_FOUND": (404, "Запись не найдена"),
    "PASSENGER_NOT_FOUND": (404, "Карточка пассажира не найдена"),
    "OFFER_CHANGED": (409, "Условия предложения изменились. Примите актуальную версию"),
    "OFFER_UNAVAILABLE": (409, "Предложение недоступно для покупки"),
    "OFFER_IDENTITY_IMMUTABLE": (409, "Рейс и код созданного тарифа изменить нельзя"),
    "HOLD_EXPIRED": (409, "Срок удержания истёк"),
    "PAYMENT_ALREADY_STARTED": (409, "Оплата этого заказа уже начата или подтверждена"),
    "PAYMENT_REQUIRED": (409, "Для выпуска требуется подтверждённая оплата"),
    "ORDER_STATE_CONFLICT": (409, "Операция недоступна в текущем состоянии заказа"),
    "ENTITY_IN_USE": (409, "Запись используется в других данных"),
    "DUPLICATE": (409, "Запись с таким ключом уже существует"),
    "RESULT_CONFLICT": (409, "Результат противоречит ранее принятому ответу"),
    "RESULT_MISMATCH": (422, "Ответ не соответствует исходной операции"),
    "INVALID_TIME_ZONE": (422, "Укажите часовой пояс IANA"),
    "INVALID_FIELDS": (422, "Проверьте значения полей запроса"),
    "UNAUTHORIZED": (401, "Требуется действующий Bearer-токен"),
    "FORBIDDEN": (403, "Операция недоступна для этой роли"),
    "DATABASE_ERROR": (500, "Ошибка при обработке запроса"),
}
RecordId = Annotated[int, Path(gt=0, le=MAX_BIGINT)]
ERROR_DESCRIPTIONS = {
    401: "Требуется действующий токен",
    403: "Операция недоступна для роли",
    404: "Запись не найдена",
    409: "Конфликт данных, версии или состояния",
    422: "Некорректный запрос или несопоставимый результат",
    500: "Ошибка обработки запроса",
}


class ApiError(Exception):
    def __init__(self, code, details=None):
        self.code = code
        self.details = details


def error_responses(*statuses):
    return {status: {"model": ErrorResponse, "description": ERROR_DESCRIPTIONS[status]} for status in statuses}


def page(items, limit, offset):
    return {"items": items, "limit": limit, "offset": offset}


def pagination(limit: Annotated[int, Query(ge=1, le=100)] = 20, offset: Annotated[int, Query(ge=0, le=MAX_BIGINT)] = 0):
    return {"limit": limit, "offset": offset}


def checked_period(date_from, date_to):
    if date_from is not None and date_to is not None and date_from >= date_to:
        raise ApiError("INVALID_FIELDS", {"date_to": "Конец периода должен быть позже начала"})


async def api_error_handler(_request: Request, error: ApiError):
    status, message = MESSAGES[error.code]
    result = {"code": error.code, "message": message}
    if error.details is not None:
        result["details"] = error.details
    headers = {"WWW-Authenticate": "Bearer"} if status == 401 else None
    return JSONResponse(result, status_code=status, headers=headers)


async def validation_handler(request: Request, error: RequestValidationError):
    fields = [{"field": ".".join(map(str, entry["loc"])), "message": entry["msg"]} for entry in error.errors()]
    return await api_error_handler(request, ApiError("INVALID_FIELDS", fields))


async def database_error_handler(request: Request, error: psycopg.Error):
    import json
    import logging

    state = error.sqlstate
    details = None
    if state == "P0001" and error.diag.message_primary in MESSAGES:
        code = error.diag.message_primary
        if code == "OFFER_CHANGED":
            details = json.loads(error.diag.message_detail)
    elif state == "23505":
        code = "DUPLICATE"
    elif state == "23503":
        code = "ENTITY_IN_USE"
    elif state and (state.startswith("22") or state in {"23502", "23514"}):
        code = "INVALID_FIELDS"
    else:
        logging.getLogger(__name__).exception("Database operation failed", exc_info=error)
        code = "DATABASE_ERROR"
    return await api_error_handler(request, ApiError(code, details))
