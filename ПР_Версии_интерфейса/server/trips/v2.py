"""Сервис trips: интерфейс версии 2, построенный вокруг ресурсов (Т4.Б3.1).

    /v2/cars          GET список, POST создать
    /v2/cars/{id}     GET, DELETE
    /v2/trips         GET список по страницам (Т4.Б3.3), POST начать
    /v2/trips/{id}    GET, PATCH изменить или завершить, DELETE

Снаружи те же адреса начинаются с /api: их передает шлюз. Действий в адресах нет: завершить поездку – значит
перевести ее поле status в finished.
"""

import datetime
import logging
from enum import StrEnum
from typing import Annotated

from fastapi import APIRouter, Header, Path, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field, ValidationError

from common import events
from common.errors import errors
from common.etags import etag, matches, tagged
from common.merge_patch import MEDIA_TYPE, merge
from common.pages import link, pack, read_cursor
from common.problems import Problem, fields
from trips import connect, outbox, repeats
from trips.links import answer, represent, trip_links
from trips.pages import COLUMNS, MAX_ID, TripQuery, cursor_page
from trips.routes import redis_events, reports, vision

router = APIRouter(prefix="/v2")
logger = logging.getLogger("zhurnal.trips")

PUBLIC = "/api/v2"                                       # как адрес выглядит снаружи: он нужен для Location и ссылок
TEXT = r"^[^\x00-\x1f]*$"                                # без управляющих символов: знак с кодом 0 база не хранит
CarId = Annotated[int, Path(ge=1, le=MAX_ID, description="Номер автомобиля")]
TripId = Annotated[int, Path(ge=1, le=MAX_ID, description="Номер поездки")]
IfMatch = Annotated[str | None, Header(alias="If-Match", description="Метка ETag версии, которую вы меняли")]
IfNoneMatch = Annotated[str | None, Header(alias="If-None-Match", description="Метка ETag копии, которая уже есть")]
IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key", max_length=64, pattern="^[!-~]+$",
                                              description="Свой ключ запроса: повтор не создаст вторую поездку")]
NOT_MODIFIED = {304: {"description": "Копия клиента не устарела"}}


class Status(StrEnum):
    ACTIVE = "active"                                    # идет
    FINISHED = "finished"                                # завершена
    CANCELLED = "cancelled"                              # отменена: машина никуда не поехала


class CarIn(BaseModel):
    plate: str = Field(min_length=1, max_length=12, pattern=TEXT, description="Государственный номер")
    model: str = Field(default="", max_length=60, pattern=TEXT, description="Марка и модель")


class CarOut(BaseModel):
    id: int
    plate: str
    model: str
    created_at: datetime.datetime


class TripIn(BaseModel):
    car_id: int = Field(ge=1, le=MAX_ID, description="Номер автомобиля")
    note: str = Field(default="", max_length=200, pattern=TEXT, description="Комментарий")


class TripEdit(BaseModel):
    """Что клиент может изменить у поездки. Остальные поля заполняет сервер."""
    status: Status
    distance_km: float | None = Field(default=None, gt=0, le=2000, description="Пройденное расстояние, км")
    note: str = Field(default="", max_length=200, pattern=TEXT, description="Комментарий")


class TripOut(BaseModel):
    id: int
    car_id: int
    status: Status
    started_at: datetime.datetime
    finished_at: datetime.datetime | None
    distance_km: float | None
    note: str


def not_found(what: str) -> Problem:
    return Problem("not-found", f"{what} нет")


def trip_or_404(trip_id: int) -> dict:
    with connect() as conn:
        row = conn.execute(f"SELECT {COLUMNS} FROM trips WHERE id = %s", [trip_id]).fetchone()
    if row is None:
        raise not_found(f"Поездки {trip_id}")
    return row


# ================================================================ З3. Автомобили

@router.post("/cars", status_code=201, response_model=CarOut, tags=["Автомобили"], summary="Добавить автомобиль",
             responses=errors(409, 422))
def create_car(car: CarIn, response: Response):
    with connect() as conn:
        row = conn.execute("""INSERT INTO cars (plate, model) VALUES (%(plate)s, %(model)s)
                              ON CONFLICT (plate) DO NOTHING RETURNING *""", car.model_dump()).fetchone()
    if row is None:
        raise Problem("plate-taken", f"Автомобиль с номером {car.plate} уже есть")
    response.headers["Location"] = f"{PUBLIC}/cars/{row['id']}"
    return row


@router.get("/cars", response_model=list[CarOut], tags=["Автомобили"], summary="Список автомобилей")
def list_cars():
    with connect() as conn:
        return conn.execute("SELECT * FROM cars ORDER BY id").fetchall()


@router.get("/cars/{car_id}", response_model=CarOut, tags=["Автомобили"], summary="Автомобиль по номеру",
            responses=errors(404, 422))
def read_car(car_id: CarId):
    with connect() as conn:
        row = conn.execute("SELECT * FROM cars WHERE id = %s", [car_id]).fetchone()
    if row is None:
        raise not_found(f"Автомобиля {car_id}")
    return row


@router.delete("/cars/{car_id}", status_code=204, tags=["Автомобили"], summary="Удалить автомобиль",
               responses=errors(404, 409, 422))
def delete_car(car_id: CarId):
    """Автомобиль с поездками не удаляется: 409, вместе с ним пропала бы история. Повторное удаление – 404."""
    with connect() as conn:
        if conn.execute("SELECT 1 FROM trips WHERE car_id = %s LIMIT 1", [car_id]).fetchone():
            raise Problem("car-has-trips", f"У автомобиля {car_id} есть поездки")
        if not conn.execute("DELETE FROM cars WHERE id = %s", [car_id]).rowcount:
            raise not_found(f"Автомобиля {car_id}")


# ================================================================ З3. Поездки

@router.post("/trips", status_code=201, response_model=TripOut, tags=["Поездки"], summary="Начать поездку",
             responses=errors(409, 422, 503))
def create_trip(trip: TripIn, response: Response, idempotency_key: IdempotencyKey = None):
    """С заголовком Idempotency-Key повтор запроса вернет ту же поездку, а не создаст вторую."""
    row, repeated = repeats.once(redis_events, idempotency_key, trip.model_dump(), lambda: insert_trip(trip))
    response.headers["Location"] = f"{PUBLIC}/trips/{row['id']}"
    response.headers["ETag"] = etag(row)
    if repeated:
        response.headers["Idempotent-Replayed"] = "true"
    return row


def insert_trip(trip: TripIn) -> dict:
    with connect() as conn:
        if conn.execute("SELECT 1 FROM cars WHERE id = %s", [trip.car_id]).fetchone() is None:
            raise Problem("invalid-request", f"Автомобиля {trip.car_id} нет")
        row = conn.execute(f"INSERT INTO trips (car_id, note) VALUES (%(car_id)s, %(note)s) RETURNING {COLUMNS}",
                           trip.model_dump()).fetchone()
    return jsonable_encoder(row)


@router.get("/trips", response_model=list[TripOut], tags=["Поездки"], summary="Список поездок",
            responses=errors(400, 422))
def list_trips(query: Annotated[TripQuery, Query()], request: Request, response: Response):
    """Страница поездок. Адреса соседних страниц – в заголовке Link: rel="next" и rel="prev"."""
    after = read_cursor(query.cursor, sort=query.sort)
    with connect() as conn:
        trips, following, previous = cursor_page(conn, query, after)
    links = [link(request, pack(place | {"sort": query.sort}), rel)
             for rel, place in (("next", following), ("prev", previous)) if place]
    if links:
        response.headers["Link"] = ", ".join(links)
    return trips


@router.get("/trips/{trip_id}", response_model=TripOut, tags=["Поездки"], summary="Поездка по номеру",
            responses=NOT_MODIFIED | errors(404, 422))
def read_trip(trip_id: TripId, request: Request, response: Response, if_none_match: IfNoneMatch = None):
    """Ответ с меткой ETag. Клиент прислал ее же в If-None-Match – 304 без тела (З3)."""
    trip = represent(request, trip_or_404(trip_id))
    return tagged(request, response, trip) or answer(request, response, trip)


@router.delete("/trips/{trip_id}", status_code=204, tags=["Поездки"], summary="Удалить поездку",
               responses=errors(404, 422, 503))
def delete_trip(trip_id: TripId):
    """Сначала снимки и отчет у соседей, потом сама поездка. Сосед недоступен – 503, поездка остается, запрос можно
    повторить. Поездки уже нет – 404: состояние системы от повтора не меняется, значит, DELETE идемпотентен."""
    trip_or_404(trip_id)
    vision.delete_trip_frames(trip_id)
    reports.delete_report(trip_id)
    with connect() as conn:
        conn.execute("DELETE FROM trips WHERE id = %s", [trip_id])


# ================================================================ З4. Частичное изменение

def edited(row: dict, patch: dict) -> TripEdit:
    """Поездка из базы и изменение -> какой она станет. Неверные значения – 422."""
    try:
        return TripEdit.model_validate(merge({name: row[name] for name in TripEdit.model_fields}, patch))
    except ValidationError as error:
        raise Problem("invalid-request", "Изменение не подходит к поездке", errors=fields(error.errors())) from None


async def read_patch(request: Request) -> dict:
    """Тело запроса: объект JSON в формате merge patch. Другой формат – 415, не объект – 422."""
    if request.headers.get("content-type", "").partition(";")[0].strip() not in (MEDIA_TYPE, "application/json"):
        raise Problem("wrong-format", f"Ожидается {MEDIA_TYPE}", headers={"Accept-Patch": MEDIA_TYPE})
    try:
        patch = await request.json()
    except ValueError:
        raise Problem("invalid-request", "Тело запроса – не JSON") from None
    if not isinstance(patch, dict):
        raise Problem("invalid-request", "Изменение – это объект JSON с полями поездки")
    return patch


PATCH_BODY = {"requestBody": {"required": True, "content": {MEDIA_TYPE: {"schema": {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": [one.value for one in Status]},
        "distance_km": {"type": ["number", "null"], "exclusiveMinimum": 0, "maximum": 2000},
        "note": {"type": ["string", "null"], "maxLength": 200, "pattern": TEXT},
    },
}}}}}


@router.patch("/trips/{trip_id}", response_model=TripOut, tags=["Поездки"], summary="Изменить или завершить поездку",
              openapi_extra=PATCH_BODY, responses=errors(404, 409, 412, 415, 422, 428))
async def patch_trip(trip_id: TripId, request: Request, response: Response, if_match: IfMatch = None):
    """Изменение принимается с меткой версии, которую клиент видел: If-Match. Без нее – 428 (З4)."""
    if if_match is None:
        raise Problem("condition-required", "Нужен заголовок If-Match с меткой ETag этой поездки")
    patch = await read_patch(request)
    trip = await run_in_threadpool(change_trip, trip_id, patch, if_match)
    response.headers["ETag"] = etag(trip)
    return trip


def check_version(row: dict, if_match: str) -> None:
    """Поездку успели изменить – 412. У поездки две метки: обычный JSON и HAL со ссылками – разные представления."""
    if not matches(if_match, {etag(row), etag({**row, "_links": trip_links(row)})}, strong=True):
        raise Problem("stale", f"Поездку {row['id']} уже изменил кто-то другой")


def change_trip(trip_id: int, patch: dict, if_match: str) -> dict:
    """Чтение, проверка и запись – одной транзакцией. FOR UPDATE: пока она не закончена, второй такой же запрос ждет,
    поэтому завершить поездку дважды нельзя, и событие будет одно."""
    with connect() as conn:
        row = conn.execute(f"SELECT {COLUMNS} FROM trips WHERE id = %s FOR UPDATE", [trip_id]).fetchone()
        if row is None:
            raise not_found(f"Поездки {trip_id}")
        check_version(row, if_match)                     # З4: строка уже заблокирована
        trip, old = edited(row, patch), Status(row["status"])
        check_transition(old, trip.status)               # З5
        check_distance(trip)
        new = conn.execute(f"""UPDATE trips SET status = %(status)s, distance_km = %(distance_km)s, note = %(note)s,
                                   finished_at = CASE WHEN %(ended)s THEN now() ELSE finished_at END
                               WHERE id = %(id)s RETURNING {COLUMNS}""",
                           {**trip.model_dump(), "ended": trip.status != old, "id": trip_id}).fetchone()
        if trip.status == Status.FINISHED and old != Status.FINISHED:      # З5
            save_event(conn, new)
    outbox.try_relay(redis_events)
    return new


# ================================================================ З5. Переходы состояния

TRANSITIONS = {Status.ACTIVE: {Status.FINISHED, Status.CANCELLED}, Status.FINISHED: set(), Status.CANCELLED: set()}


def check_transition(old: Status, new: Status) -> None:
    """То же состояние – не переход, повтор запроса ничего не ломает. Недопустимый переход – 409."""
    if new != old and new not in TRANSITIONS[old]:
        raise Problem("wrong-transition", f"Из состояния {old} нельзя перейти в {new}")


def check_distance(trip: TripEdit) -> None:
    """Расстояние есть у завершенной поездки и только у нее, иначе 422."""
    if trip.status == Status.FINISHED and trip.distance_km is None:
        raise Problem("invalid-request", "Завершенной поездке нужно поле distance_km")
    if trip.status != Status.FINISHED and trip.distance_km is not None:
        raise Problem("invalid-request", "Поле distance_km бывает только у завершенной поездки")


# ================================================================ Готовая часть

def save_event(conn, trip: dict) -> None:
    """Событие trip.finished – в исходящий ящик той же транзакцией (Т3.Б2.5): отчет и уведомление строятся по нему."""
    plate = conn.execute("SELECT plate FROM cars WHERE id = %s", [trip["car_id"]]).fetchone()["plate"]
    outbox.save(conn, events.TRIPS_STREAM, events.make_event(
        "trip.finished", trip_id=trip["id"], car_id=trip["car_id"], car_plate=plate,
        distance_km=trip["distance_km"], finished_at=trip["finished_at"]))
    logger.info("поездка %s завершена", trip["id"],
                extra={"event": "trip_finished", "trip_id": trip["id"], "distance_km": trip["distance_km"]})
