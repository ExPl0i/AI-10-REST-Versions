"""Повышенная сложность: версии по дате в заголовке Api-Version."""

import datetime

import pytest
from conftest import query

pytestmark = pytest.mark.extra
TRIP = {"id": 1, "status": "cancelled", "distance_km": 12.5}


@pytest.mark.parametrize("day, status, distance", [
    ("2026-12-20", "finished", 12), ("2027-01-09", "finished", 12), ("2027-01-10", "cancelled", 12),
    ("2027-02-28", "cancelled", 12), ("2027-03-01", "cancelled", 12.5)])
def test_chain(day, status, distance):
    from gateway.dates import downgrade
    found = downgrade(TRIP, datetime.date.fromisoformat(day))
    assert found == {"id": 1, "status": status, "distance_km": distance}
    assert TRIP["status"] == "cancelled", "исходный ответ не меняется"


def test_list_and_empty_distance():
    from gateway.dates import downgrade
    day = datetime.date(2026, 12, 20)
    assert downgrade([TRIP, {"id": 2, "status": "active", "distance_km": None}], day)[1]["distance_km"] is None


def test_through_the_gateway(old, trip):
    query("UPDATE trips.trips SET status = 'cancelled', finished_at = now()")
    seen = {day: old.get("/api/v2/trips/1", headers={"Api-Version": day}).json()["status"]
            for day in ("2026-12-20", "2027-01-15")}
    assert seen == {"2026-12-20": "finished", "2027-01-15": "cancelled"}
    assert old.get("/api/v2/trips", headers={"Api-Version": "2026-12-20"}).json()[0]["status"] == "finished"
    assert old.get("/api/v2/trips/1").json()["status"] == "cancelled", "без заголовка – самая новая версия"


def test_bad_date(old, trip):
    assert old.get("/api/v2/trips/1", headers={"Api-Version": "вчера".encode()}).status_code == 422
