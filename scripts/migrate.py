import argparse
import os

from psycopg import sql

from app.database import ROOT, USERS, connect, database_name


MIGRATIONS = ROOT / "db" / "migrations"


def bootstrap_roles():
    with connect("admin", dbname="postgres") as connection:
        connection.execute("SELECT pg_advisory_xact_lock(17344, 1)")
        for role in ("owner", "app"):
            username = USERS[role]
            password = os.environ[f"AIR_{role.upper()}_PASSWORD"]
            exists = connection.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (username,)).fetchone()
            if exists is None:
                connection.execute(
                    sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(username), sql.Literal(password))
                )


def prepare_database(name):
    if name in {"postgres", "template0", "template1"}:
        raise ValueError(f"Недопустимое имя БД проекта: {name}")
    with connect("admin", dbname="postgres", autocommit=True) as connection:
        connection.execute("SELECT pg_advisory_lock(17344, 2)")
        exists = connection.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone()
        if exists is None:
            connection.execute(sql.SQL("CREATE DATABASE {} OWNER air_owner").format(sql.Identifier(name)))
    with connect("admin", dbname=name) as connection:
        connection.execute("CREATE SCHEMA IF NOT EXISTS air AUTHORIZATION air_owner")
        connection.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(sql.Identifier(name)))
        connection.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO air_owner, air_app").format(sql.Identifier(name)))
        connection.execute(sql.SQL("GRANT TEMPORARY ON DATABASE {} TO air_owner").format(sql.Identifier(name)))


def migrate(name, target=None):
    directories = sorted(path for path in MIGRATIONS.iterdir() if path.is_dir())
    versions = {path.name.split("_", 1)[0] for path in directories}
    if target is not None and target not in versions:
        raise ValueError(f"Неизвестная версия миграции: {target}")

    with connect("owner", dbname=name, autocommit=True) as connection:
        connection.execute("SELECT pg_advisory_lock(17344, 3)")
        connection.execute("""
            CREATE TABLE IF NOT EXISTS air.schema_migrations (
                version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT clock_timestamp()
            )
        """)
        installed = {row["version"] for row in connection.execute("SELECT version FROM air.schema_migrations")}
        if target is not None and any(version > target for version in installed):
            raise ValueError("Откат миграций не предусмотрен")
        for directory in directories:
            version = directory.name.split("_", 1)[0]
            if version in installed or (target is not None and version > target):
                continue
            print(f"{name}: applying {directory.name}", flush=True)
            with connection.transaction():
                # pg_catalog is searched implicitly first. Unqualified CREATE targets air.
                connection.execute("SET LOCAL search_path = air")
                for path in sorted(directory.glob("*.sql")):
                    connection.execute(path.read_text(encoding="utf-8"))
                connection.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (version,))


def main():
    parser = argparse.ArgumentParser(description="Подготовка базы и применение версий схемы")
    parser.add_argument("--bootstrap", action="store_true", help="Создать роли и целевую БД через роль postgres")
    parser.add_argument("--database", default=database_name())
    parser.add_argument("--target")
    args = parser.parse_args()
    if args.bootstrap:
        bootstrap_roles()
        prepare_database(args.database)
    migrate(args.database, args.target)


if __name__ == "__main__":
    main()
