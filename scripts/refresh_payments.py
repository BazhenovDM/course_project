import argparse

from app.database import connect, database_name


def refresh(name):
    with connect("owner", dbname=name) as connection:
        connection.execute("REFRESH MATERIALIZED VIEW mv_daily_payments")
        return connection.execute("SELECT clock_timestamp() AS refreshed_at").fetchone()["refreshed_at"]


def main():
    parser = argparse.ArgumentParser(description="Обновление платёжной сводки")
    parser.add_argument("--database", default=database_name())
    args = parser.parse_args()
    print(f"mv_daily_payments refreshed at {refresh(args.database).isoformat()}")


if __name__ == "__main__":
    main()
