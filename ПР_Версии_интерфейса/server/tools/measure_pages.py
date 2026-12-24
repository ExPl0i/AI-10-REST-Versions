"""Замер двух способов деления на страницы (Т4.Б3.3, З5). Готовый: python tools/measure_pages.py

Работает с базой для тестов (tests/compose.db.yaml): заполняет ее поездками, читает одну и ту же страницу смещением и
курсором и показывает план запроса.
"""

import os
import pathlib
import re
import statistics
import sys
import time

SERVER = pathlib.Path(__file__).resolve().parents[1]
sys.path[:0] = [str(SERVER), str(SERVER / "tools")]
os.environ.setdefault("DATABASE_URL", "postgresql://zhurnal:zhurnal_test_pw@127.0.0.1:15432/zhurnal_test")
LIMIT, DEPTHS = 50, (0, 1_000, 10_000, 100_000, 190_000)


class Explain:
    """Соединение, которое вместо строк возвращает план запроса."""
    def __init__(self, conn):
        self.conn, self.plan = conn, []

    def execute(self, sql, params=None):
        self.plan = [row["QUERY PLAN"] for row in self.conn.execute("EXPLAIN ANALYZE " + sql, params).fetchall()]
        return self

    def fetchall(self) -> list:
        return []


def fill(conn, trips: int = 200_000) -> None:
    import seed_fleet
    if conn.execute("SELECT count(*) AS n FROM trips.trips").fetchone()["n"] < trips:
        conn.execute("TRUNCATE trips.trips, trips.cars, trips.outbox RESTART IDENTITY CASCADE")
        print(f"поездки созданы за {seed_fleet.seed(conn.execute, trips):.1f} с".replace(".", ","))


def milliseconds(read) -> float:
    """Медиана семи замеров."""
    spent = []
    for _ in range(7):
        began = time.perf_counter()
        read()
        spent.append((time.perf_counter() - began) * 1000)
    return statistics.median(spent)


def place(conn, offset: int) -> dict | None:
    """Место курсора для той же страницы: последняя строка перед ней."""
    if not offset:
        return None
    row = conn.execute("SELECT started_at::text AS value, id FROM trips ORDER BY started_at DESC, id DESC "
                       "LIMIT 1 OFFSET %s", [offset - 1]).fetchone()
    return {**row, "back": False}


def measure(conn) -> list[tuple[int, float, float]]:
    """[(пропущено строк, смещение, мс, курсор, мс)]."""
    from trips.pages import TripQuery, cursor_page, offset_page
    found, query = [], TripQuery(limit=LIMIT)
    for offset in DEPTHS:
        after = place(conn, offset)
        assert [row["id"] for row in offset_page(conn, LIMIT, offset)] == [
            row["id"] for row in cursor_page(conn, query, after)[0]], "страницы должны совпасть"
        found.append((offset, milliseconds(lambda offset=offset: offset_page(conn, LIMIT, offset)),
                      milliseconds(lambda after=after: cursor_page(conn, query, after))))
    return found


def plans(conn, offset: int = DEPTHS[-1]) -> dict[str, list[str]]:
    from trips.pages import TripQuery, cursor_page, offset_page
    after, one, two = place(conn, offset), Explain(conn), Explain(conn)
    offset_page(one, LIMIT, offset)
    cursor_page(two, TripQuery(limit=LIMIT), after)
    return {"смещение": one.plan, "курсор": two.plan}


def connect():
    import psycopg
    from psycopg.rows import dict_row
    return psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row, autocommit=True,
                           options="-c search_path=trips")


def main() -> None:
    import db
    db.init_db(os.environ["DATABASE_URL"])
    with connect() as conn:
        fill(conn)
        print("| Пропущено строк | Смещение, мс | Курсор, мс |\n| --- | --- | --- |")
        for offset, slow, fast in measure(conn):
            print(f"| {offset} | {slow:.1f} | {fast:.1f} |".replace(".", ","))
        for name, plan in plans(conn).items():
            print(f"\n{name}:")
            print("\n".join(re.sub(r"cost=\S+ ", "", line)[:150] for line in plan))


if __name__ == "__main__":
    main()
