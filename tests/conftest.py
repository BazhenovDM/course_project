from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from psycopg import sql

from app.database import connect
from app.main import app
from scripts.migrate import bootstrap_roles, migrate, prepare_database
from scripts.seed import TABLES, add_offer, reference_data


@contextmanager
def isolated_database(target=None):
    name = "airfare_test_" + uuid4().hex[:12]
    bootstrap_roles()
    prepare_database(name)
    try:
        migrate(name, target)
        yield name
    finally:
        with connect("admin", dbname="postgres", autocommit=True) as connection:
            connection.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture(scope="session")
def suite_database():
    with isolated_database() as name:
        yield name


@pytest.fixture
def empty_db(suite_database, monkeypatch):
    monkeypatch.setenv("AIR_DB_NAME", suite_database)
    with connect("owner") as connection:
        connection.execute(sql.SQL("TRUNCATE {} RESTART IDENTITY").format(
            sql.SQL(", ").join(map(sql.Identifier, TABLES)),
        ))
    return suite_database


@pytest.fixture
def catalog(empty_db):
    departure = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=2)
    with connect("owner") as connection:
        reference_data(connection, 2)
        offer_id = add_offer(connection, "T001", "SVO", "KZN", departure, 5100)
        offer = connection.execute("SELECT * FROM flight_offers WHERE id = %s", (offer_id,)).fetchone()
        passenger = connection.execute("SELECT id FROM passengers WHERE customer_id = 1").fetchone()["id"]
        foreign_passenger = connection.execute("SELECT id FROM passengers WHERE customer_id = 2").fetchone()["id"]
    return {
        "offer_id": offer_id, "offer_version": offer["version"], "flight_id": offer["flight_id"],
        "passenger_id": passenger, "foreign_passenger_id": foreign_passenger, "departure": departure,
    }


@pytest.fixture
def api(empty_db, monkeypatch):
    monkeypatch.setenv("AIR_CUSTOMER1_TOKEN", "test-buyer-1")
    monkeypatch.setenv("AIR_CUSTOMER2_TOKEN", "test-buyer-2")
    monkeypatch.setenv("AIR_STAFF_TOKEN", "test-staff-token")
    with TestClient(app) as client:
        yield client
