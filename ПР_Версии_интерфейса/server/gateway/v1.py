"""Версия 1 поверх версии 2 (Т4.Б3.5). Логика поездок живет в одном месте, в версии 2. Здесь только перевод.

    клиент ── POST /api/trips/5/finish ──► переходник ── GET /v2/trips/5, PATCH /v2/trips/5 ──► trips

Версия 1 обещала клиентам то, чего в версии 2 нет: номер автомобиля и число снимков внутри поездки, список без
страниц, старый вид ошибок. Эти обещания выполняет переходник.
"""

import asyncio
import datetime
from typing import Annotated

import httpx
from fastapi import APIRouter, Header, HTTPException, Path, Query, Response
from prometheus_client import Counter
from pydantic import BaseModel, Field

from common.clients import ServiceUnavailable

router = APIRouter(prefix="/api")
clients: dict = {}                                       # заполняет gateway/app.py: имя сервиса -> клиент
TOGETHER = 10                                            # больше десяти запросов к соседям сразу не отправляем
TripId = Annotated[int, Path(ge=1, description="Номер поездки")]


class CarIn(BaseModel):
    plate: str = Field(min_length=1, max_length=12, description="Государственный номер, например А123ВС42")
    model: str = Field(default="", max_length=60, description="Марка и модель")


class CarOut(CarIn):
    id: int
    created_at: datetime.datetime


class TripIn(BaseModel):
    car_id: int = Field(ge=1, description="Номер автомобиля")
    note: str = Field(default="", max_length=200, description="Комментарий")


class FinishIn(BaseModel):
    distance_km: float = Field(gt=0, le=2000, description="Пройденное расстояние, км")


class TripOut(BaseModel):
    id: int
    car_id: int
    car_plate: str
    status: str = Field(description="active – идет, finished – завершена")
    started_at: datetime.datetime
    finished_at: datetime.datetime | None
    distance_km: float | None
    note: str
    frames_count: int | None = Field(description="Сколько снимков пришло; null, если сервис vision недоступен")
    last_sign: str | None = Field(description="Последний распознанный знак")


# ================================================================ З1. Перевод

OLD_STATUS = {"active": "active", "finished": "finished"}         # TODO З1: чем для старого клиента будет cancelled


def old_trip(trip: dict, plate: str, stats: dict | None) -> dict:
    """Поездка версии 2 -> поездка версии 1. Состояния cancelled старые клиенты не знают: для них поездка завершена."""
    # TODO З1: поля trip, а к ним car_plate, frames_count, last_sign; status – через OLD_STATUS
    # TODO З1: stats бывает None (vision не ответил) – тогда frames_count и last_sign тоже None
    raise NotImplementedError("З1: перевода поездки еще нет")



def old_error(problem: dict):
    """Описание проблемы -> прежнее поле detail: строка или список ошибок по полям."""
    # TODO З1: есть errors – список {"loc": [...], "msg": ...}, иначе строка из detail
    raise NotImplementedError("З1: перевода ошибки еще нет")



async def ask(method: str, path: str, **options) -> httpx.Response:
    """Запрос к версии 2 сервиса trips. Ответ с ошибкой становится ошибкой версии 1."""
    response = await clients["trips"].request(method, "/v2" + path, **options)
    if response.status_code == 503:
        raise ServiceUnavailable(response.json().get("service", "trips"))
    if response.status_code >= 400:
        raise HTTPException(status_code=response.status_code, detail=old_error(response.json()))
    return response


async def frame_stats(trip_id: int) -> dict | None:
    """Сведения о снимках. Сервис vision не ответил – None, поездку это не портит."""
    try:
        response = await clients["vision"].get(f"/trips/{trip_id}/stats", timeout=2.0)
    except ServiceUnavailable:
        return None
    return response.json() if response.status_code == 200 else None


async def full_trip(trip: dict) -> dict:
    """Поездка версии 1 собирается из трех ответов: поездка уже есть, автомобиль и снимки спрашиваем одновременно."""
    car, stats = await asyncio.gather(ask("GET", f"/cars/{trip['car_id']}"), frame_stats(trip["id"]))
    return old_trip(trip, car.json()["plate"], stats)


async def get_trip(trip_id: int) -> dict:
    return await full_trip((await ask("GET", f"/trips/{trip_id}")).json())


# ================================================================ З1. Адреса версии 1

@router.post("/cars", status_code=201, response_model=CarOut, tags=["Версия 1"], summary="Добавить автомобиль")
async def create_car(car: CarIn):
    return (await ask("POST", "/cars", json=car.model_dump())).json()


@router.get("/cars", response_model=list[CarOut], tags=["Версия 1"], summary="Список автомобилей")
async def list_cars():
    return (await ask("GET", "/cars")).json()


@router.post("/trips", status_code=201, response_model=TripOut, tags=["Версия 1"], summary="Начать поездку")
async def create_trip(trip: TripIn, response: Response,
                      idempotency_key: Annotated[str | None, Header(min_length=1, max_length=64)] = None):
    """Версия 1 обещала: незнакомый автомобиль – 404, повтор с тем же ключом – 200. В версии 2 это 422 и 201."""
    # TODO З1: сначала автомобиль (GET /cars/{id}): его нет – ask сам ответит 404
    # TODO З1: POST /trips с заголовком Idempotency-Key, если клиент его прислал
    # TODO З1: в ответе есть заголовок idempotent-replayed – код 200 и get_trip, иначе old_trip с нулем снимков
    raise NotImplementedError("З1: создания поездки еще нет")



@router.get("/trips", response_model=list[TripOut], tags=["Версия 1"], summary="Список поездок")
async def list_trips(car_id: Annotated[int | None, Query(ge=1)] = None,
                     status: Annotated[str | None, Query(pattern="^(active|finished)$")] = None):
    """Версия 1 отдавала все поездки сразу, поэтому страницы версии 2 читаем до конца по ссылкам next.
    Состояние проверяем после перевода: отмененные поездки для старого клиента завершенные."""
    # TODO З1: GET /trips с params: sort=id, limit=100 и car_id, если он есть
    # TODO З1: следующая страница – page.links["next"]["url"], параметры из нее достанет httpx.URL(...).params
    # TODO З1: отобрать по status уже после перевода через OLD_STATUS
    # TODO З1: номера автомобилей взять одним запросом GET /cars, снимки – frame_stats, по TOGETHER запросов сразу
    raise NotImplementedError("З1: списка еще нет")



@router.get("/trips/{trip_id}", response_model=TripOut, tags=["Версия 1"], summary="Поездка по номеру")
async def read_trip(trip_id: TripId):
    return await get_trip(trip_id)


@router.post("/trips/{trip_id}/finish", response_model=TripOut, tags=["Версия 1"], summary="Завершить поездку")
async def finish_trip(trip_id: TripId, body: FinishIn):
    """Действие finish -> изменение состояния. Версия 2 отвечает на повтор 200, а версия 1 обещала 409.

    Метка ETag не дает двум клиентам завершить поездку вместе: второй получит 412, прочитает ее снова и увидит,
    что она уже завершена. Поэтому попыток две: 412 бывает и от правки примечания."""
    # TODO З1: прочитать поездку; она не active – 409 «Поездка N уже завершена»
    # TODO З1: PATCH с If-Match и типом application/merge-patch+json, ответ перевести через full_trip
    # TODO З1: пришло 412 – прочитать и попробовать еще один раз
    raise NotImplementedError("З1: завершения еще нет")



@router.delete("/trips/{trip_id}", status_code=204, tags=["Версия 1"], summary="Удалить поездку")
async def delete_trip(trip_id: TripId):
    await ask("DELETE", f"/trips/{trip_id}")
    return Response(status_code=204)


# ================================================================ З2. Версия 1 устарела

DEPRECATED = datetime.datetime(2027, 2, 1, tzinfo=datetime.UTC)                 # с этого дня о версии 1 предупреждаем
SUNSET = datetime.datetime(2027, 6, 30, 23, 59, 59, tzinfo=datetime.UTC)        # после этого дня она может исчезнуть
MIGRATION = "/api/v2/migration"                                                 # описание перехода

# Адрес версии 1 -> чем его заменить. Пояснения отдает адрес MIGRATION.
SUCCESSORS = {
    "/api/cars": ("/api/v2/cars", "то же самое"),
    "/api/trips": ("/api/v2/trips", "список приходит страницами, следующая – в заголовке Link"),
    "/api/trips/{id}": ("/api/v2/trips/{id}", "номер автомобиля – в /api/v2/cars/{id}"),
    "/api/trips/{id}/finish": ("/api/v2/trips/{id}", "PATCH со status: finished и заголовком If-Match"),
    "/api/trips/{id}/frames": ("/api/v2/trips/{id}/frames", "список приходит страницами"),
    "/api/trips/{id}/report": ("/api/v2/trips/{id}/report", "то же самое, есть ETag"),
    "/api/frames/{id}/image": ("/api/v2/frames/{id}/image", "то же самое, копию можно хранить год"),
    "/api/model": ("/api/v2/model", "то же самое"),
}
# Имена клиентов для метрики. Список закрытый: User-Agent придумывает клиент, и каждый новый завел бы новый ряд.
KNOWN_CLIENTS = {"dispatcher", "car", "insurance", "locust", "python-httpx", "curl"}
V1_REQUESTS = Counter("v1_requests_total", "Запросы к версии 1", ["client", "route"])


def is_old(path: str) -> bool:
    """Версия 1 – все адреса /api/..., кроме версии 2 и служебной сводки."""
    # TODO З2
    raise NotImplementedError("З2: проверки адреса еще нет")



def client_name(user_agent: str) -> str:
    """dispatcher/2.1 (Windows) -> dispatcher. Незнакомые – other."""
    # TODO З2: часть до знака /, строчными буквами; нет в KNOWN_CLIENTS – other
    raise NotImplementedError("З2: имени клиента еще нет")



def warning_headers(path: str, route: str) -> dict:
    """Заголовки об устаревании: с какого дня (RFC 9745), до какого (RFC 8594) и куда переходить."""
    # TODO З2: Deprecation: @секунды (DEPRECATED.timestamp()); Sunset: Wed, 30 Jun 2027 23:59:59 GMT (strftime)
    # TODO З2: Link: <MIGRATION>; rel="deprecation"
    # TODO З2: route есть в SUCCESSORS – еще <новый адрес>; rel="successor-version", вместо {id} номер из path
    raise NotImplementedError("З2: заголовков еще нет")
