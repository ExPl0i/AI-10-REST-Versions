"""Версия 2 на настоящей базе: машины и поездки, коды ответов."""

import pytest

PATCH = {"Content-Type": "application/merge-patch+json"}


def change(api, path: str, body: dict):
    """Прочитать поездку и изменить ее, как это делает клиент: с меткой прочитанной версии (Т4.Б3.4)."""
    tag = api.get(path).headers.get("ETag", "*")
    return api.patch(path, json=body, headers=PATCH | {"If-Match": tag})


@pytest.fixture
def car(api) -> dict:
    return api.post("/v2/cars", json={"plate": "А001АА42"}).json()


@pytest.fixture
def trip(api, car) -> dict:
    return api.post("/v2/trips", json={"car_id": car["id"], "note": "утро"}).json()


def test_created_has_location(api):
    answer = api.post("/v2/cars", json={"plate": "А001АА42"})
    assert answer.status_code == 201
    assert answer.headers["Location"].endswith(f"/cars/{answer.json()['id']}")


def test_same_plate_is_409(api, car):
    assert api.post("/v2/cars", json={"plate": car["plate"]}).status_code == 409


def test_car_with_trips_stays(api, car, trip):
    assert api.delete(f"/v2/cars/{car['id']}").status_code == 409


def test_car_without_trips_goes(api, car):
    assert [api.delete(f"/v2/cars/{car['id']}").status_code for _ in range(2)] == [204, 404]


def test_trip_is_finished_by_patch(api, trip):
    answer = change(api, f"/v2/trips/{trip['id']}", {"status": "finished", "distance_km": 12.5})
    assert answer.status_code == 200
    assert (answer.json()["status"], answer.json()["distance_km"], answer.json()["note"]) == ("finished", 12.5, "утро")


def test_finished_trip_does_not_start_again(api, trip):
    path = f"/v2/trips/{trip['id']}"
    change(api, path, {"status": "finished", "distance_km": 12.5})
    assert change(api, path, {"status": "active"}).status_code == 409


@pytest.mark.parametrize("method, path, body, code", [
    ("GET", "/v2/trips/99", None, 404), ("GET", "/v2/cars/99", None, 404), ("GET", "/v2/trips/0", None, 422),
    ("POST", "/v2/trips", {"car_id": 99}, 422), ("DELETE", "/v2/trips/99", None, 404),
])
def test_errors(api, method, path, body, code):
    assert api.request(method, path, json=body).status_code == code


def test_active_trips_of_a_car(api, car, trip):
    found = api.get("/v2/trips", params={"status": "active", "car_id": car["id"]}).json()
    assert [one["id"] for one in found] == [trip["id"]]
    assert api.get("/v2/trips", params={"status": "finished"}).json() == []
