"""Страницы списка поездок не повторяют и не пропускают строки, даже когда список растет во время чтения (Т4.Б3.3)."""

import pytest

from trips import connect
from trips.pages import TripQuery, cursor_page, offset_page

LIMIT = 10


# ================================================================ З2. Проверка

def read_everything(read_page, add_trip) -> list[int]:
    """Читает список до конца и возвращает номера поездок по порядку чтения.

    read_page(after) возвращает (номера поездок страницы, место следующей страницы или None). Первая страница –
    read_page(None). После каждой страницы, кроме последней, появляется новая поездка: add_trip()."""
    found, after = [], None
    while True:
        numbers, after = read_page(after)
        found += numbers
        if after is None:
            return found
        add_trip()


def check_pages(read_page, add_trip, before: set[int]) -> None:
    """before – номера поездок, которые были до начала чтения. Каждая обязана встретиться, и ни одна – дважды."""
    found = read_everything(read_page, add_trip)
    assert len(found) == len(set(found)), "поездка встретилась дважды"
    assert before <= set(found), "поездка пропущена"


# ================================================================ З2, З3. Два способа

@pytest.fixture
def trips(api):
    """35 поездок. У каждых пяти одинаковое время начала. add() начинает новую поездку."""
    from conftest import query
    query("INSERT INTO trips.cars (plate) VALUES ('А001АА42')")
    query("""INSERT INTO trips.trips (car_id, started_at)
             SELECT 1, now() - (n / 5 + 1) * interval '1 hour' FROM generate_series(0, 34) n""")

    class Trips:
        before = {row["id"] for row in query("SELECT id FROM trips.trips")}

        @staticmethod
        def add() -> None:
            query("INSERT INTO trips.trips (car_id) VALUES (1)")
    return Trips


def test_offset_repeats(trips):
    """Смещение на растущем списке ошибается: проверка обязана это заметить."""
    def read_page(offset):
        with connect() as conn:
            rows = offset_page(conn, LIMIT, offset or 0)
        return [row["id"] for row in rows], (offset or 0) + LIMIT if len(rows) == LIMIT else None

    with pytest.raises(AssertionError, match="дважды"):
        check_pages(read_page, trips.add, trips.before)


def test_cursor_is_exact(trips):
    def read_page(after):
        with connect() as conn:
            rows, following, _ = cursor_page(conn, TripQuery(limit=LIMIT), after)
        return [row["id"] for row in rows], following

    check_pages(read_page, trips.add, trips.before)
