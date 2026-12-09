import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from statistics import median

from psycopg import sql

from app.database import ROOT, connect, database_name, query
from scripts.seed import TABLES


INDEXES = (
    "flights_by_route_departure", "orders_by_customer_created",
    "open_cases_by_opened", "open_cases_by_reason_opened",
)
INDEX_DDL = ROOT / "db" / "migrations" / "0003_read_indexes" / "01_indexes.sql"


def benchmark_queries(as_of):
    route_day = as_of.astimezone(timezone.utc).date() + timedelta(days=1)
    return {
        "Q1": ("q1_offers", dict(
            origin="SVO", destination="KZN", departure_date=route_day, as_of=as_of, max_price=None,
            sort="departure", limit=20, offset=0,
        )),
        "Q2": ("q2_orders", dict(
            customer_id=2, state=None, date_from=as_of - timedelta(days=150), date_to=as_of,
            limit=20, offset=0,
        )),
        "Q3": ("q3_support_cases", dict(
            state="open", reason=None, date_from=as_of - timedelta(days=150), date_to=as_of,
            as_of=as_of, limit=20, offset=0,
        )),
        "Q3 (причина)": ("q3_support_cases", dict(
            state="open", reason="issue_unknown", date_from=as_of - timedelta(days=150), date_to=as_of,
            as_of=as_of, limit=20, offset=0,
        )),
    }


def plan_nodes(node):
    yield node
    for child in node.get("Plans", []):
        yield from plan_nodes(child)


def exclusive_time(node):
    elapsed = node["Actual Total Time"] * node["Actual Loops"]
    child_time = sum(child["Actual Total Time"] * child["Actual Loops"] for child in node.get("Plans", []))
    return max(0, elapsed - child_time)


def describe(plan):
    root = plan["Plan"]
    node = max(plan_nodes(root), key=exclusive_time)
    name = " ".join(filter(None, (node["Node Type"], node.get("Relation Name"), node.get("Index Name"))))
    return plan["Execution Time"], root.get("Shared Hit Blocks", 0), root.get("Shared Read Blocks", 0), name


def capture(connection, queries, warmups, repeats):
    evidence = {}
    results = {}
    connection.execute("ANALYZE")
    for label, (filename, params) in queries.items():
        statement = query(filename)
        results[label] = connection.execute(statement, params).fetchall()
        for _ in range(warmups):
            connection.execute(statement, params).fetchall()
        explanation = "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + statement
        evidence[label] = [
            connection.execute(explanation, params).fetchone()["QUERY PLAN"][0] for _ in range(repeats)
        ]
    return evidence, results


def benchmark(name, as_of, warmups, repeats):
    queries = benchmark_queries(as_of)
    with connect("owner", dbname=name) as connection:
        connection.execute("SELECT pg_advisory_xact_lock(17344, 5)")
        counts = {
            table: connection.execute(sql.SQL("SELECT count(*) AS count FROM {}").format(sql.Identifier(table))).fetchone()["count"]
            for table in TABLES
        }
        if counts["orders"] < 100_000:
            raise ValueError(f"{name}: требуется отдельная база с минимум 100 000 заказов")
        environment = connection.execute("""
            SELECT version() AS version, current_setting('shared_buffers') AS shared_buffers,
                current_setting('work_mem') AS work_mem, current_setting('random_page_cost') AS random_page_cost,
                current_setting('effective_cache_size') AS effective_cache_size,
                current_setting('max_parallel_workers_per_gather') AS parallel_workers
        """).fetchone()
        for index in INDEXES:
            connection.execute(sql.SQL("DROP INDEX IF EXISTS {}").format(sql.Identifier("air", index)))
        baseline, expected = capture(connection, queries, warmups, repeats)
        connection.execute(INDEX_DDL.read_text(encoding="utf-8"))
        indexed, actual = capture(connection, queries, warmups, repeats)
        if expected != actual:
            raise RuntimeError("Результаты запросов изменились после добавления индексов")
        # Leave the selected database and its original index configuration as found.
        connection.rollback()
    return {
        "environment": environment, "counts": counts, "database": name, "as_of": as_of,
        "params": {label: params for label, (_, params) in queries.items()},
        "warmups": warmups, "repeats": repeats, "before": baseline, "after": indexed,
        "result_counts": {label: len(rows) for label, rows in actual.items()}, "results_equal": True,
    }


def summary(run):
    lines = [
        "# Сравнение SQL-запросов на профиле perf",
        "",
        f"База `{run['database']}`, опорный момент `{run['as_of'].isoformat()}`.",
        f"PostgreSQL: {run['environment']['version']}.",
        "",
        f"Для каждого запроса выполнены {run['warmups']} прогрева и {run['repeats']} замеров в каждом варианте.",
        "Перед каждым вариантом выполнен `ANALYZE`. Запросы, параметры и результаты совпали.",
        "Измерения отражают прогретый экземпляр контейнера. Время сети и сериализации API в замеры не входит.",
        "В таблице показаны медианы времени выполнения и блоков корневого узла. "
        "Указан самый затратный узел плана медианного замера по оценке собственного времени.",
        "",
        "| Запрос | Строк результата | До, мс | После, мс | До, hit/read | После, hit/read | Узел до | Узел после |",
        "|---|---:|---:|---:|---:|---:|---|---|",
    ]
    for label, count in run["result_counts"].items():
        rows = [sorted(map(describe, run[phase][label])) for phase in ("before", "after")]
        metrics = [tuple(median(row[i] for row in values) for i in range(3)) for values in rows]
        nodes = [value[len(value) // 2][3] for value in rows]
        before, after = metrics
        lines.append(
            f"| {label} | {count} | {before[0]:.3f} | {after[0]:.3f} | {before[1]:g}/{before[2]:g} | "
            f"{after[1]:g}/{after[2]:g} | {nodes[0]} | {nodes[1]} |"
        )
    lines.extend(["", "## Параметры, объёмы и планы", ""])
    lines.append("Все параметры, размеры таблиц, настройки экземпляра и планы каждого прогона сохранены в [plans.json](plans.json).")
    lines.append("")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Сравнить планы и реальные времена Q1–Q3 до и после индексов")
    parser.add_argument("--database", default=f"{database_name()}_perf")
    parser.add_argument("--as-of", type=datetime.fromisoformat, required=True)
    parser.add_argument("--warmups", type=int, default=3)
    parser.add_argument("--repeats", type=int, default=7)
    parser.add_argument("--output", type=Path, default=ROOT / "docs" / "benchmarks")
    args = parser.parse_args()
    if args.database == database_name() or args.warmups < 1 or args.repeats < 3 or args.as_of.utcoffset() is None:
        parser.error("Нужны отдельная БД, as_of с поясом, хотя бы один прогрев и минимум три замера")
    result = benchmark(args.database, args.as_of, args.warmups, args.repeats)
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "plans.json").write_text(json.dumps(result, indent=2, default=str, ensure_ascii=False) + "\n", encoding="utf-8")
    (args.output / "results.md").write_text(summary(result), encoding="utf-8")
    print(summary(result))


if __name__ == "__main__":
    main()
