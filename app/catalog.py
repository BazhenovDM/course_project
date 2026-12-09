from dataclasses import dataclass
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from psycopg import sql
from psycopg.errors import ForeignKeyViolation
from pydantic import create_model

from app.auth import buyer, staff
from app.database import connect
from app.http import ApiError, RecordId, error_responses, page, pagination
from app.models import (
    AirlineInput, AirportInput, CustomerInput, FlightInput, Identifier, InputModel, OfferChanges, OfferInput, PassengerInput,
)
from app.responses import OutputModel, Page


@dataclass(frozen=True)
class Resource:
    table: str
    path: str
    model: type[InputModel]
    search_fields: tuple[str, ...]
    update_model: type[InputModel] | None = None


RESOURCES = (
    Resource("airports", "/staff/airports", AirportInput, ("iata", "name", "city")),
    Resource("airlines", "/staff/airlines", AirlineInput, ("code", "name")),
    Resource("flights", "/staff/flights", FlightInput, (
        "flight_number", "airline_id", "origin_airport_id", "destination_airport_id",
    )),
    Resource("flight_offers", "/staff/offers", OfferInput, ("fare_code", "flight_id"), OfferChanges),
    Resource("customers", "/staff/customers", CustomerInput, ("name", "email")),
    Resource("passengers", "/passengers", PassengerInput, ("name",)),
)


def scoped_id(record_id, customer):
    if customer is None:
        return sql.SQL("id = %s"), [record_id]
    return sql.SQL("id = %s AND customer_id = %s"), [record_id, customer]


def register_resource(router, resource):
    is_passenger = resource.table == "passengers"
    scope = buyer if is_passenger else staff
    tag = "Пассажиры" if is_passenger else "Справочники"
    table = sql.Identifier(resource.table)
    create_model_type = resource.model
    type_name = create_model_type.__name__.removesuffix("Input")
    update_fields = (resource.update_model or resource.model).model_fields
    patch_model_type = create_model(
        f"{type_name}Patch",
        __base__=InputModel,
        **{name: (field.rebuild_annotation(), None) for name, field in update_fields.items()},
    )
    output_fields = {name: (field.annotation, ...) for name, field in create_model_type.model_fields.items()}
    if resource.table == "flight_offers":
        output_fields["version"] = (int, ...)
    if is_passenger:
        output_fields["customer_id"] = (Identifier, ...)
    record_type = create_model(type_name, __base__=OutputModel, id=(Identifier, ...), **output_fields)

    @router.get(resource.path, tags=[tag], name=f"list_{resource.table}", response_model=Page[record_type])
    def list_rows(
        customer: Annotated[int | None, Depends(scope)],
        paging: Annotated[dict, Depends(pagination)],
        q: Annotated[str | None, Query(max_length=100)] = None,
        sort: str = "id",
    ):
        column = sort.removeprefix("-")
        if column not in {"id", *resource.model.model_fields}:
            raise ApiError("INVALID_FIELDS", {"sort": "Неизвестное поле сортировки"})
        direction = sql.SQL("DESC" if sort.startswith("-") else "ASC")
        conditions = [sql.SQL("TRUE")]
        parameters = []
        if is_passenger:
            conditions.append(sql.SQL("customer_id = %s"))
            parameters.append(customer)
        if q is not None:
            conditions.append(sql.SQL("({})").format(sql.SQL(" OR ").join(
                sql.SQL("{}::text ILIKE %s").format(sql.Identifier(field)) for field in resource.search_fields
            )))
            parameters.extend([f"%{q}%"] * len(resource.search_fields))
        order_by = sql.SQL("{} {}").format(sql.Identifier(column), direction)
        if column != "id":
            order_by += sql.SQL(", id")
        with connect() as connection:
            rows = connection.execute(
                sql.SQL("SELECT * FROM {} WHERE {} ORDER BY {} LIMIT %s OFFSET %s").format(
                    table, sql.SQL(" AND ").join(conditions), order_by,
                ),
                (*parameters, paging["limit"], paging["offset"]),
            ).fetchall()
        return page(rows, **paging)

    @router.get(
        resource.path + "/{record_id}", tags=[tag], name=f"get_{resource.table}",
        response_model=record_type, responses=error_responses(404),
    )
    def get_row(record_id: RecordId, customer: Annotated[int | None, Depends(scope)]):
        condition, parameters = scoped_id(record_id, customer)
        with connect() as connection:
            row = connection.execute(sql.SQL("SELECT * FROM {} WHERE {}").format(table, condition), parameters).fetchone()
        if row is None:
            raise ApiError("NOT_FOUND")
        return row

    @router.post(
        resource.path, tags=[tag], name=f"create_{resource.table}", status_code=201,
        response_model=record_type, responses=error_responses(409),
    )
    def create_row(body: create_model_type, customer: Annotated[int | None, Depends(scope)]):
        fields = body.model_dump()
        if is_passenger:
            fields["customer_id"] = customer
        try:
            with connect() as connection:
                row = connection.execute(
                    sql.SQL("INSERT INTO {} ({}) VALUES ({}) RETURNING *").format(
                        table, sql.SQL(", ").join(map(sql.Identifier, fields)),
                        sql.SQL(", ").join(sql.Placeholder() for _ in fields),
                    ),
                    tuple(fields.values()),
                ).fetchone()
        except ForeignKeyViolation as error:
            raise ApiError("INVALID_FIELDS", {"reference": "Связанный справочник не найден"}) from error
        return row

    @router.patch(
        resource.path + "/{record_id}", tags=[tag], name=f"update_{resource.table}",
        response_model=record_type, responses=error_responses(404, 409),
    )
    def update_row(record_id: RecordId, body: patch_model_type, customer: Annotated[int | None, Depends(scope)]):
        fields = body.model_dump(exclude_unset=True)
        if not fields:
            raise ApiError("INVALID_FIELDS", {"body": "Укажите хотя бы одно изменяемое поле"})
        condition, parameters = scoped_id(record_id, customer)
        try:
            with connect() as connection:
                row = connection.execute(
                    sql.SQL("UPDATE {} SET {} WHERE {} RETURNING *").format(
                        table, sql.SQL(", ").join(
                            sql.SQL("{} = %s").format(sql.Identifier(field)) for field in fields
                        ), condition,
                    ),
                    (*fields.values(), *parameters),
                ).fetchone()
        except ForeignKeyViolation as error:
            raise ApiError("INVALID_FIELDS", {"reference": "Связанный справочник не найден"}) from error
        if row is None:
            raise ApiError("NOT_FOUND")
        return row

    @router.delete(
        resource.path + "/{record_id}", tags=[tag], name=f"delete_{resource.table}",
        status_code=204, responses=error_responses(404, 409),
    )
    def delete_row(record_id: RecordId, customer: Annotated[int | None, Depends(scope)]):
        condition, parameters = scoped_id(record_id, customer)
        with connect() as connection:
            row = connection.execute(
                sql.SQL("DELETE FROM {} WHERE {} RETURNING id").format(table, condition), parameters,
            ).fetchone()
        if row is None:
            raise ApiError("NOT_FOUND")
        return Response(status_code=204)


router = APIRouter(responses=error_responses(401, 403))
for resource in RESOURCES:
    register_resource(router, resource)
