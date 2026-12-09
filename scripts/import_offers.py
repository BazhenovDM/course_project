import argparse
import csv
from pathlib import Path

from psycopg import IntegrityError
from pydantic import ValidationError, model_validator

from app.database import connect, database_name
from app.models import AirlineCode, Code, Iata, InputModel, Price, Terms, ZonedTime


class OfferRow(InputModel):
    airline_code: AirlineCode
    flight_number: Code
    origin: Iata
    destination: Iata
    departure_at: ZonedTime
    arrival_at: ZonedTime
    fare_code: Code
    price: Price
    fare_terms: Terms

    @model_validator(mode="after")
    def check_flight(self):
        if self.origin == self.destination:
            raise ValueError("Аэропорты отправления и прибытия должны различаться")
        if self.arrival_at <= self.departure_at:
            raise ValueError("Время прибытия должно быть позже отправления")
        return self


class ImportFailed(Exception):
    def __init__(self, errors):
        self.errors = sorted(errors)
        super().__init__("\n".join(f"Строка {line}: {why}" for line, why in self.errors))


def parse_rows(file):
    reader = csv.DictReader(file, strict=True)
    parsed = []
    errors = []
    try:
        fields = reader.fieldnames or []
        if set(fields) != set(OfferRow.model_fields) or len(fields) != len(OfferRow.model_fields):
            raise ImportFailed([(1, "Неверные заголовки. Ожидаются " + ", ".join(OfferRow.model_fields))])
        for row in reader:
            try:
                if None in row:
                    raise ValueError("Лишние столбцы")
                parsed.append((reader.line_num, OfferRow.model_validate(row)))
            except ValidationError as error:
                details = "; ".join(
                    f"{'.'.join(map(str, entry['loc'])) or 'рейс'}: {entry['msg']}" for entry in error.errors()
                )
                errors.append((reader.line_num, details))
            except ValueError as error:
                errors.append((reader.line_num, str(error)))
    except csv.Error as error:
        errors.append((reader.line_num, str(error)))
    if not parsed and not errors:
        errors.append((1, "Файл не содержит предложений"))
    return parsed, errors


def insert_row(connection, data):
    airline = connection.execute("SELECT id FROM airlines WHERE code = %s FOR KEY SHARE", (data.airline_code,)).fetchone()
    if airline is None:
        raise ValueError(f"Нет перевозчика {data.airline_code}")
    airports = {row["iata"]: row["id"] for row in connection.execute(
        "SELECT id, iata FROM airports WHERE iata IN (%s, %s) ORDER BY iata FOR KEY SHARE",
        (data.origin, data.destination),
    )}
    missing = {data.origin, data.destination} - airports.keys()
    if missing:
        raise ValueError("Нет аэропорта " + ", ".join(sorted(missing)))
    key = (airline["id"], data.flight_number, data.departure_at)
    attributes = (airports[data.origin], airports[data.destination], data.arrival_at)
    flight = connection.execute("""
        INSERT INTO flights (
            airline_id, flight_number, departure_at, origin_airport_id, destination_airport_id, arrival_at
        ) VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (airline_id, flight_number, departure_at) DO NOTHING RETURNING id
    """, (*key, *attributes)).fetchone()
    if flight is None:
        flight = connection.execute("""
            SELECT id, origin_airport_id, destination_airport_id, arrival_at
            FROM flights WHERE (airline_id, flight_number, departure_at) = (%s, %s, %s)
            FOR SHARE
        """, key).fetchone()
        if flight is None or tuple(flight[field] for field in ("origin_airport_id", "destination_airport_id", "arrival_at")) != attributes:
            raise ValueError("Атрибуты не совпадают с вылетом с тем же перевозчиком, номером и временем")

    result = connection.execute("""
        INSERT INTO flight_offers (flight_id, fare_code, price, fare_terms)
        VALUES (%s, %s, %s, %s) ON CONFLICT (flight_id, fare_code) DO NOTHING RETURNING id
    """, (flight["id"], data.fare_code, data.price, data.fare_terms)).fetchone()
    if result is None:
        raise ValueError(f"Тариф {data.fare_code} уже существует для вылета")


def import_csv(path, name):
    with path.open(encoding="utf-8-sig", newline="") as file:
        parsed, errors = parse_rows(file)
    with connect("owner", dbname=name) as connection, connection.transaction():
        for line, row in sorted(parsed, key=lambda pair: (
            pair[1].airline_code, pair[1].flight_number, pair[1].departure_at, pair[0],
        )):
            try:
                with connection.transaction():
                    insert_row(connection, row)
            except ValueError as error:
                errors.append((line, str(error)))
            except IntegrityError as error:
                errors.append((line, f"Нарушено ограничение {error.diag.constraint_name}"))
        if errors:
            raise ImportFailed(errors)
    return len(parsed)


def main():
    parser = argparse.ArgumentParser(description="Атомарный импорт вылетов и тарифов из CSV")
    parser.add_argument("file", type=Path)
    parser.add_argument("--database", default=database_name())
    args = parser.parse_args()
    try:
        count = import_csv(args.file, args.database)
    except (ImportFailed, OSError, UnicodeError) as error:
        parser.exit(1, f"{error}\nПакет откатан.\n")
    print(f"Загружено предложений: {count}")


if __name__ == "__main__":
    main()
