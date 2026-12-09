import psycopg
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import RedirectResponse

from app import catalog, orders, staff
from app.database import connect
from app.http import ApiError, api_error_handler, database_error_handler, error_responses, validation_handler


app = FastAPI(title="Бронирование и покупка авиабилетов", version="1.0.0", responses=error_responses(422, 500))
app.add_exception_handler(ApiError, api_error_handler)
app.add_exception_handler(RequestValidationError, validation_handler)
app.add_exception_handler(psycopg.Error, database_error_handler)

app.include_router(orders.router)
app.include_router(staff.router)
app.include_router(catalog.router)


@app.get("/", include_in_schema=False)
def open_docs():
    return RedirectResponse("/docs")


@app.get("/health", tags=["Сервис"])
def health():
    with connect() as connection:
        connection.execute("SELECT 1 FROM v_order_summary LIMIT 0")
    return {"status": "ok"}
