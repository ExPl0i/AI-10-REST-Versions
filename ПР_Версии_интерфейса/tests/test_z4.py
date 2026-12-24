"""З4. Терпимый клиент: ответ будущей версии его не ломает."""

import datetime

import pytest

TODAY = {"id": 12, "car_id": 1, "status": "active", "started_at": "2026-12-01T08:30:00Z", "finished_at": None,
         "distance_km": 12.5, "note": "утро"}


def test_today():
    from client import parse_trip
    trip = parse_trip(TODAY)
    assert (trip.id, trip.car_id, trip.distance_km, trip.note) == (12, 1, 12.5, "утро")
    assert trip.started_at == datetime.datetime(2026, 12, 1, 8, 30, tzinfo=datetime.UTC)
    assert trip.status_name == "идет" and trip.can_finish


def test_unknown_fields():
    from client import parse_trip
    future = TODAY | {"driver": {"id": 3, "name": "Иванов"}, "tags": ["ночь"], "_links": {}}
    assert parse_trip(future) == parse_trip(TODAY)


def test_unknown_status():
    from client import parse_trip
    trip = parse_trip(TODAY | {"status": "paused"})
    assert trip.status_name == "paused", "показываем как есть"
    assert not trip.can_finish, "что можно делать в незнакомом состоянии, мы не знаем"


@pytest.mark.parametrize("name, value", [("distance_km", None), ("note", "")])
def test_optional_fields(name, value):
    from client import parse_trip
    less = {key: one for key, one in TODAY.items() if key != name}
    assert getattr(parse_trip(less), name) == value


def test_required_field_is_still_required():
    """Терпимость не значит «проглотить все»: без номера поездки работать нельзя."""
    from client import parse_trip
    with pytest.raises(KeyError):
        parse_trip({key: one for key, one in TODAY.items() if key != "id"})


@pytest.mark.parametrize("status, name, what", [
    (412, "stale", "прочитать заново"), (428, "condition-required", "прислать If-Match"),
    (409, "trip-is-paused", "исправить запрос"), (507, "disk-is-full", "повторить позже")])
def test_errors(status, name, what):
    from client import advice
    assert advice(status, {"type": f"/api/v2/problems/{name}", "status": status}) == what


def test_error_without_type():
    from client import advice
    assert advice(502, {}) == "повторить позже"


def test_real_answer(api, old):
    """Настоящий ответ версии 2."""
    from client import parse_trip
    api.post("/v2/cars", json={"plate": "А001АА42"})
    api.post("/v2/trips", json={"car_id": 1})
    assert [parse_trip(one).status_name for one in old.get("/api/v2/trips").json()] == ["идет"]
