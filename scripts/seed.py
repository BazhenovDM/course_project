import argparse
import json
from datetime import datetime, timedelta, timezone

from psycopg import sql

from app.database import ROOT, connect, database_name
from scripts.migrate import migrate, prepare_database


TABLES = (
    "airports", "airlines", "flights", "flight_offers", "customers", "passengers", "orders", "order_terms",
    "supplier_operations", "holds", "payment_attempts", "tickets", "support_cases", "order_events", "audit_log",
)

AIRPORTS = (
    ("SVO", "Шереметьево", "Москва", "Europe/Moscow"),
    ("KZN", "Казань", "Казань", "Europe/Moscow"),
    ("LED", "Пулково", "Санкт-Петербург", "Europe/Moscow"),
    ("VKO", "Внуково", "Москва", "Europe/Moscow"),
    ("AER", "Сочи", "Сочи", "Europe/Moscow"),
    ("SVX", "Кольцово", "Екатеринбург", "Asia/Yekaterinburg"),
    ("OVB", "Толмачёво", "Новосибирск", "Asia/Novosibirsk"),
    ("IKT", "Иркутск", "Иркутск", "Asia/Irkutsk"),
    ("VVO", "Кневичи", "Владивосток", "Asia/Vladivostok"),
    ("KGD", "Храброво", "Калининград", "Europe/Kaliningrad"),
    ("KUF", "Курумоч", "Самара", "Europe/Samara"),
    ("UFA", "Уфа", "Уфа", "Asia/Yekaterinburg"),
)

SCENARIOS = (
    "awaiting_hold", "hold_rejected", "hold_unknown", "ready_to_pay", "awaiting_payment", "payment_unknown",
    "payment_declined", "paid", "ticketed", "issue_unknown", "issue_declined", "paid_hold_expired",
    "ticketed_after_decline",
)


def reference_data(connection, customers):
    with connection.cursor() as cursor:
        cursor.executemany("INSERT INTO airports (iata, name, city, time_zone) VALUES (%s, %s, %s, %s)", AIRPORTS)
    connection.execute("INSERT INTO airlines (code, name) VALUES ('ZZ', 'Учебные авиалинии'), ('ZX', 'Северный рейс')")
    connection.execute("""
        INSERT INTO customers (id, name, email) OVERRIDING SYSTEM VALUE
        SELECT n, 'Покупатель ' || n, 'buyer' || n || '@example.test' FROM generate_series(1, %s) AS s(n);
    """, (customers,))
    connection.execute("SELECT setval(pg_get_serial_sequence('customers', 'id'), %s)", (customers,))
    connection.execute("""
        INSERT INTO passengers (customer_id, name, birth_date)
        SELECT id, 'Пассажир ' || id, date '1990-01-01' + (id % 365)::integer FROM customers ORDER BY id
    """)


def add_offer(connection, number, origin, destination, departure, price, fare="BASIC"):
    flight = connection.execute("""
        INSERT INTO flights (
            airline_id, flight_number, origin_airport_id, destination_airport_id, departure_at, arrival_at
        )
        SELECT l.id, %s, o.id, d.id, %s, %s
        FROM airlines l CROSS JOIN airports o CROSS JOIN airports d
        WHERE l.code = 'ZZ' AND o.iata = %s AND d.iata = %s
        RETURNING id
    """, (number, departure, departure + timedelta(hours=2), origin, destination)).fetchone()
    return connection.execute("""
        INSERT INTO flight_offers (flight_id, fare_code, price, fare_terms)
        VALUES (%s, %s, %s, 'Ручная кладь до 10 кг') RETURNING id
    """, (flight["id"], fare, price)).fetchone()["id"]


def stage_orders(connection):
    connection.execute("""
        CREATE TEMP TABLE generated_orders (
            order_id bigint DEFAULT nextval(pg_get_serial_sequence('orders', 'id')),
            customer_id bigint NOT NULL, passenger_id bigint NOT NULL, offer_id bigint NOT NULL,
            created_at timestamptz NOT NULL, scenario text NOT NULL
        ) ON COMMIT DROP
    """)


def write_history(connection):
    connection.execute((ROOT / "db" / "fixtures" / "history.sql").read_text(encoding="utf-8"))


def analytics(connection):
    reference_data(connection, 2)
    day = datetime(2025, 1, 10, 9, tzinfo=timezone.utc)
    stage_orders(connection)
    for position, (day_offset, destination, price, scenario) in enumerate((
        (0, "KZN", 1000, "ticketed"),
        (0, "KZN", 1400, "paid"),
        (0, "LED", 1100, "ready_to_pay"),
        (2, "LED", 2000, "ticketed"),
        (2, "KZN", 1300, "ticketed_after_decline"),
    )):
        created = day + timedelta(days=day_offset, minutes=position * 20)
        offer_id = add_offer(connection, f"C{position}", "SVO", destination, created + timedelta(days=1), price)
        connection.execute("""
            INSERT INTO generated_orders (customer_id, passenger_id, offer_id, created_at, scenario)
            SELECT 1, id, %s, %s, %s FROM passengers WHERE customer_id = 1
        """, (offer_id, created, scenario))
    write_history(connection)


def bulk_flights(connection, flights, as_of, seed):
    connection.execute("""
        WITH airports_by_slot AS (
            SELECT id, row_number() OVER (ORDER BY iata) - 1 AS slot FROM airports
        ), flights_to_load AS (
            SELECT n,
                (hashtextextended('origin' || n, %(seed)s) & 2147483647) %% %(airport_count)s AS origin_slot,
                1 + (hashtextextended('destination' || n, %(seed)s) & 2147483647) %% (%(airport_count)s - 1) AS hop,
                date_trunc('day', %(as_of)s::timestamptz) - interval '62 days'
                    + make_interval(
                        days => ((hashtextextended('day' || n, %(seed)s) & 2147483647) %% 128)::integer,
                        mins => ((hashtextextended('minute' || n, %(seed)s) & 2147483647) %% 1440)::integer
                    ) AS departure
            FROM generate_series(1, %(flights)s) AS s(n)
        ), inserted AS (
            INSERT INTO flights (
                airline_id, flight_number, origin_airport_id, destination_airport_id, departure_at, arrival_at
            )
            SELECT l.id, 'Z' || f.n, o.id, d.id, f.departure, f.departure + interval '2 hours'
            FROM flights_to_load f JOIN airports_by_slot o ON o.slot = f.origin_slot
            JOIN airports_by_slot d ON d.slot = (f.origin_slot + f.hop) %% %(airport_count)s
            JOIN airlines l ON l.code = CASE WHEN f.n %% 3 = 0 THEN 'ZX' ELSE 'ZZ' END
            ORDER BY f.n
            RETURNING id, flight_number
        )
        INSERT INTO flight_offers (flight_id, fare_code, price, fare_terms)
        SELECT i.id, v.code, 3000 + (substr(i.flight_number, 2)::integer %% 2500) + v.addon, v.terms
        FROM inserted i CROSS JOIN (VALUES
            ('BASIC', 0, 'Ручная кладь до 10 кг'),
            ('FLEX', 1700, 'Ручная кладь и багаж до 23 кг')
        ) AS v(code, addon, terms)
        ORDER BY i.id, v.code
    """, {"flights": flights, "airport_count": len(AIRPORTS), "as_of": as_of, "seed": seed})


def bulk_orders(connection, orders, customers, as_of, seed, demo_offer):
    stage_orders(connection)
    connection.execute("""
        WITH offers_by_slot AS MATERIALIZED (
            SELECT a.id, f.departure_at, row_number() OVER (ORDER BY a.id) AS slot
            FROM flight_offers a JOIN flights f ON f.id = a.flight_id
        ), picks AS (
            SELECT n, 1 + (hashtextextended('buyer' || n, %(seed)s) & 2147483647) %% %(customers)s AS buyer,
                1 + (hashtextextended('fare' || n, %(seed)s) & 2147483647)
                    %% (SELECT count(*) FROM offers_by_slot) AS fare_slot,
                (%(scenarios)s::text[])[1 + (n - 1) %% cardinality(%(scenarios)s::text[])] AS scenario
            FROM generate_series(1, %(orders)s) AS s(n)
        )
        INSERT INTO generated_orders (customer_id, passenger_id, offer_id, created_at, scenario)
        SELECT p.customer_id, p.id, CASE WHEN picks.n <= 13 THEN %(demo_offer)s ELSE offered.id END,
            CASE WHEN picks.n = 4 THEN %(as_of)s::timestamptz - interval '5 minutes'
                WHEN picks.n <= 13 THEN %(as_of)s::timestamptz - interval '2 days' + picks.n * interval '22 minutes'
                ELSE least(offered.departure_at - interval '2 days',
                           %(as_of)s::timestamptz - interval '2 days' - (picks.n %% 60) * interval '1 day'
                           + (picks.n %% 1440) * interval '1 minute') END,
            picks.scenario
        FROM picks JOIN offers_by_slot offered ON offered.slot = picks.fare_slot
        JOIN passengers p ON p.customer_id = CASE WHEN picks.n <= 13 THEN 1 ELSE picks.buyer END
        ORDER BY picks.n
    """, {
        "orders": orders, "customers": customers, "as_of": as_of, "seed": seed,
        "demo_offer": demo_offer, "scenarios": list(SCENARIOS),
    })
    write_history(connection)


def generate(name, profile, seed, as_of, orders=None):
    if as_of.utcoffset() is None:
        raise ValueError("Укажите as_of с часовым поясом")
    minimum = {"demo": 1000, "perf": 100_000}.get(profile)
    if orders is not None and (minimum is None or orders < minimum):
        raise ValueError("Допустимый минимум: demo — 1 000, perf — 100 000. analytics имеет фиксированный объём.")
    with connect("owner", dbname=name) as connection:
        connection.execute("SELECT pg_advisory_xact_lock(17344, 4)")
        if connection.execute("SELECT (EXISTS (SELECT FROM airports) OR EXISTS (SELECT FROM orders)) AS loaded").fetchone()["loaded"]:
            raise ValueError("Набор загружается в чистую базу. Укажите новую целевую БД.")
        if profile == "analytics":
            analytics(connection)
        else:
            orders = orders or (1200 if profile == "demo" else 100_000)
            customers = max(24, orders // 50)
            reference_data(connection, customers)
            slot = as_of.astimezone(timezone.utc).replace(hour=9, minute=0, second=0, microsecond=0) + timedelta(days=1)
            demo_offer = add_offer(connection, "DEMO101", "SVO", "KZN", slot, 5100)
            add_offer(connection, "DEMO102", "SVO", "LED", slot, 6500)
            bulk_flights(connection, max(360, orders // 4), as_of, seed)
            bulk_orders(connection, orders, customers, as_of, seed, demo_offer)
            connection.execute("""
                UPDATE flight_offers SET price = price + 250, fare_terms = 'Ручная кладь до 10 кг, условия обновлены'
                WHERE id = %s
            """, (demo_offer,))
        return {
            table: connection.execute(sql.SQL("SELECT count(*) AS count FROM {}").format(sql.Identifier(table))).fetchone()["count"]
            for table in TABLES
        }


def main():
    parser = argparse.ArgumentParser(description="Воспроизводимые наборы демонстрации, аналитики и измерений")
    parser.add_argument("--profile", required=True, choices=["demo", "perf", "analytics"])
    parser.add_argument("--database")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--as-of", type=datetime.fromisoformat)
    parser.add_argument("--orders", type=int)
    args = parser.parse_args()
    name = args.database or (database_name() if args.profile == "demo" else f"{database_name()}_{args.profile}")
    if args.profile != "demo" and name == database_name():
        parser.error("Укажите отдельную целевую БД для perf или analytics")
    if args.profile != "demo" or args.database:
        prepare_database(name)
        migrate(name)
    as_of = args.as_of or datetime.now(timezone.utc).replace(microsecond=0)
    try:
        counts = generate(name, args.profile, args.seed, as_of, args.orders)
    except ValueError as error:
        parser.error(str(error))
    print(json.dumps({"profile": args.profile, "database": name, "seed": args.seed, "as_of": as_of.isoformat(), "rows": counts},
                     indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
