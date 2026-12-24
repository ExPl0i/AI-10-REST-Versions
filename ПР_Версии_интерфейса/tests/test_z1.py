"""З1. Версия 1 работает через переходник к версии 2."""

import pathlib

import pytest
from conftest import SERVER, query

FIELDS = {"id", "car_id", "car_plate", "status", "started_at", "finished_at", "distance_km", "note", "frames_count",
          "last_sign"}
NEW = {"id": 7, "car_id": 1, "status": "cancelled", "started_at": "2026-12-23T10:00:00Z", "finished_at": None,
       "distance_km": None, "note": ""}


def test_old_trip():
    from gateway.v1 import old_trip
    trip = old_trip(NEW, "А001АА42", {"frames_count": 3, "last_sign": "Стоп"})
    assert set(trip) == FIELDS and trip["car_plate"] == "А001АА42" and trip["frames_count"] == 3
    assert trip["status"] == "finished", "состояния cancelled в версии 1 не было"
    assert old_trip({**NEW, "status": "active"}, "А001АА42", None)["frames_count"] is None


def test_old_error():
    from gateway.v1 import old_error
    assert old_error({"type": "/api/v2/problems/not-found", "detail": "Поездки 7 нет"}) == "Поездки 7 нет"
    found = old_error({"detail": "Неверно", "errors": [{"field": "body.car_id", "message": "мало"}]})
    assert found == [{"loc": ["body", "car_id"], "msg": "мало"}]


def test_trip_is_the_same(old, trip):
    assert set(trip) == FIELDS and trip["status"] == "active" and trip["frames_count"] == 0
    found = old.get("/api/trips/1").json()
    assert found["car_plate"] == "А001АА42" and found["frames_count"] == 3 and found["last_sign"] == "Стоп"


def test_logic_lives_in_version_2(old, trip):
    """Шлюз обращается только к версии 2, а в сервисе поездок старых адресов больше нет."""
    old.get("/api/trips/1")
    old.post("/api/trips/1/finish", json={"distance_km": 5})
    assert old.seen and all(" /v2/" in one for one in old.seen), old.seen
    assert "/finish" not in pathlib.Path(SERVER / "trips/routes.py").read_text(encoding="utf-8")


def test_finish(old, trip):
    done = old.post("/api/trips/1/finish", json={"distance_km": 7.5})
    assert done.status_code == 200 and done.json()["status"] == "finished" and done.json()["distance_km"] == 7.5
    again = old.post("/api/trips/1/finish", json={"distance_km": 7.5})
    assert again.status_code == 409 and "уже завершена" in again.json()["detail"]
    assert old.post("/api/trips/9/finish", json={"distance_km": 1}).status_code == 404


def test_finish_after_a_change(old, trip, monkeypatch):
    """Между чтением и изменением кто-то поправил примечание: 412. Переходник читает поездку заново."""
    from gateway import app
    trips, changed = app.clients["trips"], []
    send = trips.request

    async def request(method, path, **options):
        if method == "PATCH" and not changed:
            changed.append(query("UPDATE trips.trips SET note = 'обед' WHERE id = 1"))
        return await send(method, path, **options)

    monkeypatch.setattr(trips, "request", request)
    done = old.post("/api/trips/1/finish", json={"distance_km": 7.5})
    assert done.status_code == 200 and done.json()["note"] == "обед", "чужая правка на месте"


def test_create(old, trip):
    assert old.post("/api/trips", json={"car_id": 99}).status_code == 404, "версия 2 ответила бы 422"
    key = {"Idempotency-Key": "a-1"}
    codes = [old.post("/api/trips", json={"car_id": 1}, headers=key).status_code for _ in range(2)]
    assert codes == [201, 200], "версия 2 на повтор ответила бы 201"


def test_list_is_whole(old, trip):
    query("INSERT INTO trips.trips (car_id, status) SELECT 1, 'cancelled' FROM generate_series(1, 250)")
    found = old.get("/api/trips").json()
    assert [one["id"] for one in found] == list(range(1, 252)), "страницы прочитаны до конца, порядок по номеру"
    assert len(old.get("/api/trips?status=finished").json()) == 250
    assert [one["id"] for one in old.get("/api/trips?status=active&car_id=1").json()] == [1]
    assert old.get("/api/trips?car_id=2").json() == []


@pytest.mark.parametrize("method, path, body, code", [
    ("GET", "/api/trips/9", None, 404), ("POST", "/api/cars", {"plate": "А001АА42"}, 409),
    ("POST", "/api/cars", {"plate": ""}, 422), ("GET", "/api/trips/0", None, 422),
])
def test_errors_look_old(old, trip, method, path, body, code):
    answer = old.request(method, path, json=body)
    assert answer.status_code == code and answer.headers["content-type"] == "application/json"
    assert set(answer.json()) == {"detail"}


def test_delete(old, trip):
    assert old.delete("/api/trips/1").status_code == 204
    assert old.delete("/api/trips/1").status_code == 404


def test_neighbours_are_down(old, trip, monkeypatch):
    """Нет vision – поездка без снимков. Нет сервиса поездок – 503 в прежнем виде."""
    import httpx
    from gateway import app

    def refuse(request):
        raise httpx.ConnectError("нет соединения")

    down = httpx.AsyncClient(transport=httpx.MockTransport(refuse), base_url="http://neighbour")
    monkeypatch.setattr(app.clients["vision"], "http", down)
    assert old.get("/api/trips/1").json()["frames_count"] is None
    monkeypatch.setattr(app.clients["trips"], "http", down)
    answer = old.get("/api/trips/1")
    assert answer.status_code == 503 and answer.json()["service"] == "trips"


def test_page_of_a_trip(old, trip):
    page = old.get("/api/trips/1/page").json()
    assert page["trip"]["car_plate"] == "А001АА42" and page["trip"]["frames_count"] == 3
    assert old.get("/api/trips/9/page").status_code == 404
