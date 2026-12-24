"""Шлюз «Бортового журнала» (Т3.Б1.2; Т3.Б1.5 – несколько копий vision; Т3.Б2.2 – асинхронный;
Т3.Б2.5 – сервис уведомлений; Т4.Б2.3 – список копий vision; Т4.Б2.4 – две версии модели;
Т4.Б3.1 – адреса версии 2).
Запуск из папки server:  uvicorn gateway.app:app --port 8000

Клиент знает один адрес – шлюз – и прежние адреса монолита /api/...: для него ничего не изменилось.
Шлюз по таблице ROUTES решает, какому сервису передать запрос, и превращает адрес шлюза в адрес сервиса:

    POST /api/trips/5/frames   ->  vision   POST /trips/5/frames
    GET  /api/trips/5/report   ->  reports  GET  /reports/5
    GET  /api/trips/5          ->  trips    GET  /trips/5
    GET  /api/notifications    ->  notifications  GET  /notifications   (Т3.Б2.5)
    PATCH /api/v2/trips/5      ->  trips    PATCH /v2/trips/5           (Т4.Б3.1)

Правила вызова (таблица «Взаимодействие и отказы»): подключение 1 с, ответ REQUEST_TIMEOUT (5 с),
у /classify и /frames – 10 с; идемпотентные запросы – до 3 попыток с задержкой 0,1 × 2ⁿ с; у каждого
сервиса свой предохранитель: 5 отказов подряд – 10 с сервис не вызывается. У vision несколько копий, и предохранитель
свой у каждой: 3 отказа подряд – 10 с запросы идут в остальные (Т4.Б2.3).
Если сервис недоступен – ответ 503 {"detail": "сервис reports недоступен", "service": "reports"}.

Т3.Б2.2: шлюз только ждет ответов соседей и ничего не считает, поэтому все его обработчики – сопрограммы
(async def), а клиенты – асинхронные (AsyncServiceClient на httpx.AsyncClient). Один поток цикла событий
держит сотни одновременных запросов: пока один ждет ответа trips, шлюз принимает следующие (З2).
    GET /api/health            сводка: все сервисы опрашиваются одновременно (asyncio.gather)
    GET /api/trips/{id}/page   страница поездки: поездка, снимки и отчет – три запроса одновременно
    WS  /api/trips/{id}/telemetry   поток показаний датчиков через веб-сокет (повышенная сложность)

Т3.Б2.3: POST /api/batches и GET /api/batches/{id} передаются vision (пакет снимков, ответ 202).
"""

import asyncio
import contextlib
import json  # noqa: F401
import re
import time
from typing import Annotated

import httpx
from fastapi import HTTPException, Path, Query, Request, Response, WebSocket, WebSocketDisconnect
from opentelemetry import trace

from common import problems
from common.aclients import AsyncServiceClient
from common.breaker import CircuitBreaker
from common.canary import CANARY, STABLE, Canary
from common.clients import ServiceUnavailable
from common.replicas import Replicas
from common.request_id import REQUEST_ID_HEADER, current_request_id
from common.service import create_app
from config import settings
from gateway import dates, telemetry, v1  # noqa: F401
from gateway.versions import Shadow, observe

SERVICES = {"trips": settings.trips_url, "vision": settings.vision_url, "reports": settings.reports_url,
            "notifications": settings.notifications_url}

# (шаблон адреса шлюза, сервис, адрес в сервисе). Порядок важен: подходит первый совпавший шаблон,
# поэтому частные адреса (/api/trips/5/report) стоят раньше общих (/api/trips/...).
ROUTES = [
    (r"/api/v2/trips/(?P<id>[^/]+)/report", "reports", "/v2/trips/{id}/report"),   # версия 2 (Т4.Б3.1)
    (r"/api/v2/trips/(?P<id>[^/]+)/frames", "vision", "/v2/trips/{id}/frames"),
    (r"/api/(?P<rest>v2/(model|frames(/.*)?))", "vision", "/{rest}"),          # файл снимка, паспорт (Т4.Б3.4)
    (r"/api/(?P<rest>v2/(cars|trips)(/.*)?)", "trips", "/{rest}"),
    (r"/api/trips/(?P<id>[^/]+)/report", "reports", "/reports/{id}"),
    (r"/api/reports", "reports", "/reports"),
    (r"/api/trips/(?P<id>[^/]+)/frames", "vision", "/trips/{id}/frames"),
    (r"/api/(?P<rest>classify|model|frames(/.*)?)", "vision", "/{rest}"),
    (r"/api/(?P<rest>batches(/.*)?)", "vision", "/{rest}"),          # пакеты снимков (Т3.Б2.3)
    (r"/api/(?P<rest>(cars|trips)(/.*)?)", "trips", "/{rest}"),      # TODO З1: убрать, когда готов переходник
    (r"/api/(?P<rest>notifications(/.*)?)", "notifications", "/{rest}"),   # уведомления (Т3.Б2.5)
]
# Шаблоны адресов для метрик (Т4.Б1.4). У передачи запросов один маршрут /api/{path}, по нему ничего не разберешь.
# Список закрытый: адрес придумывает клиент, и каждый новый завел бы в Prometheus новый ряд.
METRIC_ROUTES = {
    "/api/cars", "/api/trips", "/api/trips/{id}", "/api/trips/{id}/finish", "/api/trips/{id}/frames",
    "/api/trips/{id}/report", "/api/reports", "/api/classify", "/api/model", "/api/frames/{id}",
    "/api/frames/{id}/image", "/api/batches", "/api/batches/{id}", "/api/notifications",
    "/api/v2/cars", "/api/v2/cars/{id}", "/api/v2/trips", "/api/v2/trips/{id}", "/api/v2/trips/{id}/frames",
    "/api/v2/trips/{id}/report", "/api/v2/frames/{id}/image", "/api/v2/model", "/api/v2/problems/{name}",
    v1.MIGRATION,
}
SLOW_TIMEOUT = 10.0                                      # распознавание идет дольше обычного запроса
SAFE_POSTS = {"/classify"}                               # ничего не сохраняют: не ответила одна копия – спросим другую
SAFE_TIMEOUT = 3.0                                       # поэтому и ждать одну копию долго незачем
FORWARD_HEADERS = {"content-type", "accept", "idempotency-key", "if-match", "if-none-match"}
RETURN_HEADERS = {"content-type", "location", "retry-after", "accept-patch", "link", "etag", "cache-control",
                  "idempotent-replayed", "x-instance", "x-model-version"}     # две последние: копия и версия модели
API_VERSION = "api-version"                              # день, на который рассчитан клиент (Т4.Б3.5)
CAR_HEADER = "x-car-id"                                  # номер машины: по нему выбирается версия модели (Т4.Б2.4)
VERSIONED = re.compile(r"/classify|(/v2)?/trips/[^/]+/frames")   # запросы, на которые отвечает модель

# Асинхронные клиенты: один на сервис на все время работы шлюза. vision работает в нескольких копиях: вместо одного
# предохранителя на сервис у него список копий, где предохранитель свой у каждой (common/replicas.py).
clients = {
    name: AsyncServiceClient(name, url, timeout=settings.request_timeout, connect_timeout=1.0, attempts=3,
                             base_delay=0.1, breaker=CircuitBreaker(failure_threshold=5, reset_timeout=10.0, name=name))
    for name, url in SERVICES.items() if name != "vision"
}
for name, url in ((STABLE, settings.vision_url), (CANARY, settings.vision_canary_url)):
    clients[name] = AsyncServiceClient(name, url, timeout=settings.request_timeout, connect_timeout=1.0, attempts=3,
                                       base_delay=0.1, replicas=Replicas(url))
canary = Canary(settings.redis_url)                      # какая доля машин у новой версии модели
shadow = Shadow(clients[CANARY])                         # теневой режим


@contextlib.asynccontextmanager
async def lifespan(app):
    watching = [asyncio.create_task(one.watch())         # списки копий и доля обновляются, пока шлюз работает
                for one in (clients[STABLE].replicas, clients[CANARY].replicas, canary)]
    yield
    for task in watching:
        task.cancel()
    await canary.aclose()
    for client in clients.values():                    # при остановке шлюза закрыть открытые соединения
        await client.aclose()


app = create_app(
    "gateway",
    title="Бортовой журнал: шлюз",
    description="Единая точка входа. Передает запросы /api/... сервисам trips, vision, reports, notifications.",
    lifespan=lifespan,
)


def find_route(path: str) -> tuple[str, str] | None:
    """Адрес шлюза -> (сервис, адрес в сервисе) или None, если такого адреса нет."""
    for pattern, service, target in ROUTES:
        match = re.fullmatch(pattern, path)
        if match:
            return service, target.format(**match.groupdict())
    return None


def metric_route(path: str) -> str:
    """Шаблон адреса для метрик: /api/trips/12 -> /api/trips/{id}. Незнакомый адрес -> other."""
    template = re.sub(r"/\d+(?=/|$)", "/{id}", path)
    return template if template in METRIC_ROUTES else "other"


def timeout_for(target: str) -> float:
    if target in SAFE_POSTS:
        return SAFE_TIMEOUT
    slow = "/frames" in target or target == "/batches"   # архив до 1000 снимков
    return SLOW_TIMEOUT if slow else settings.request_timeout


# ================================================================ Сводка (З2)

async def ask_health(name: str, url: str = "") -> dict | None:
    """Ответ /health или None, если за секунду нет ответа с кодом 200. Без повторов и предохранителя: сводка должна
    показывать, что происходит сейчас."""
    headers = {REQUEST_ID_HEADER: current_request_id.get() or ""}
    try:
        response = await clients[name].http.get(url + "/health", timeout=1.0, headers=headers)
    except httpx.TransportError:
        return None
    return response.json() if response.status_code == 200 else None


async def service_health(name: str) -> dict | None:
    """Состояние сервиса или None. Если копий несколько, опрашиваются все: copies – сколько ответило, version – версии
    через запятую. Две версии сразу бывают, пока идет поочередное обновление."""
    replicas = clients[name].replicas
    if replicas is None:
        return await ask_health(name)
    answers = [one for one in await asyncio.gather(*(ask_health(name, url) for url in replicas.known)) if one]
    if not answers:
        return None
    return {**answers[0], "version": ", ".join(sorted({one["version"] for one in answers})), "copies": len(answers)}


@app.get("/api/health", tags=["Служебное"], summary="Сводка: состояние каждого сервиса")
async def health_summary() -> dict:
    """Опрашивает /health всех сервисов одновременно: сводка готова за время самого медленного, а не за сумму."""
    *answers, new = await asyncio.gather(*(service_health(name) for name in (*SERVICES, CANARY)))
    found = dict(zip(SERVICES, answers, strict=True))
    services = {name: "ok" if answer else "unavailable" for name, answer in found.items()}
    status = "ok" if all(state == "ok" for state in services.values()) else "degraded"
    return {"status": status, "version": settings.version, "services": services,
            "versions": {name: (answer or {}).get("version") for name, answer in found.items()},
            "copies": {"vision": (found["vision"] or {}).get("copies", 0)},
            "model_version": (found["vision"] or {}).get("model_version"),
            "canary": {"share": canary.share, "shadow": canary.shadow,
                       "model_version": (new or {}).get("model_version")}}


# ================================================================ Страница поездки (З2)

def unavailable(result) -> bool:
    """Соседа нет: нет ответа (ServiceUnavailable) или ответ 5xx. Другие исключения – ошибка в коде, их не прячем."""
    if isinstance(result, ServiceUnavailable):
        return True
    if isinstance(result, BaseException):
        raise result
    return result.status_code >= 500


@app.get("/api/trips/{trip_id}/page", tags=["Поездки"], summary="Страница поездки: поездка, снимки и отчет")
async def trip_page(trip_id: Annotated[int, Path(ge=1, description="Номер поездки")]) -> dict:
    """Три сервиса опрашиваются одновременно: страница готова за время самого медленного из них.

    Поездки нет – 404; сервис поездок недоступен – 503 (без поездки страницы нет). Снимки и отчет
    необязательны: если vision или reports недоступен, поле равно null, а имя сервиса – в списке unavailable.
    Отчета еще нет (404 от reports) – report равен null, но это не отказ."""
    trip, frames, report = await asyncio.gather(
        clients["trips"].get(f"/trips/{trip_id}"),       # TODO З1: v1.get_trip(trip_id)
        clients["vision"].get(f"/trips/{trip_id}/frames"),
        clients["reports"].get(f"/reports/{trip_id}"),
        return_exceptions=True,
    )
    # TODO З1: v1.get_trip отдает готовый словарь или исключение: if isinstance(trip, BaseException): raise trip
    if unavailable(trip):
        raise ServiceUnavailable("trips")
    if trip.status_code == 404:
        raise HTTPException(status_code=404, detail=f"Поездки с номером {trip_id} нет")
    page = {"trip": trip.json(), "frames": None, "report": None, "unavailable": []}
    for name, key, answer in (("vision", "frames", frames), ("reports", "report", report)):
        if unavailable(answer):
            page["unavailable"].append(name)
        elif answer.status_code == 200:
            page[key] = answer.json()
        elif key == "frames":
            page[key] = []                              # снимков нет
    return page


# ================================================================ Телеметрия (повышенная сложность)

@app.websocket("/api/trips/{trip_id}/telemetry")
async def trip_telemetry(
    websocket: WebSocket,
    trip_id: int,
    count: Annotated[int, Query(ge=1, le=10000)] = 10,
    interval: Annotated[float, Query(ge=0.01, le=10)] = 0.2,
):
    """Отправляет клиенту count показаний датчиков по мере появления.

    Две задачи работают одновременно: send_readings отправляет показания, wait_disconnect слушает клиента.
    Если клиент отключился, это видно сразу, а не при следующей отправке (до нее может пройти interval секунд):
    задача отправки отменяется, отмена приходит в генератор на его await, и блок finally закрывает канал датчика."""
    await websocket.accept()

    async def send_readings():
        async with contextlib.aclosing(telemetry.readings(trip_id, count, interval)) as stream:
            async for reading in stream:
                await websocket.send_json(reading)

    async def wait_disconnect():
        while (await websocket.receive())["type"] != "websocket.disconnect":
            pass                                        # сообщения клиента не нужны: ждем только отключения

    sender = asyncio.create_task(send_readings())
    listener = asyncio.create_task(wait_disconnect())
    done, pending = await asyncio.wait({sender, listener}, return_when=asyncio.FIRST_COMPLETED)
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)        # дождаться отмены: канал уже закрыт
    if sender in done:
        try:
            sender.result()                             # ошибка при отправке – клиент ушел в этот момент
        except WebSocketDisconnect:
            return
        await websocket.close()


# ================================================================ Две версии модели (Т4.Б2.4)

async def ask_model(track: str, target: str, options: dict) -> httpx.Response:
    """Снимок – той версии, которая досталась машине. Каждый ответ попадает в метрики с меткой track.
    Новая версия не ответила совсем, а запрос можно повторить – отвечает основная: водитель ничего не заметит."""
    started, status, version = time.perf_counter(), 503, "unknown"
    try:
        response = await clients[track].request("POST", target, **options)
        status, version = response.status_code, response.headers.get("x-model-version", "unknown")
    except ServiceUnavailable:
        if track == STABLE or not options["safe"]:
            raise
        response = None
    finally:
        observe(track, version, status, time.perf_counter() - started)
    if response is None:
        return await ask_model(STABLE, target, options)
    if track == STABLE and target == "/classify":
        shadow.send(canary.shadow, response, target, options)
    return response


# ================================================================ Каталог ошибок (Т4.Б3.4)

@app.get("/api/v2/problems/{name}", tags=["Служебное"], summary="Что значит тип ошибки")
def problem_page(name: str, request: Request) -> dict:
    """Сюда ведет поле type любого ответа с ошибкой."""
    request.scope["metric_route"] = "/api/v2/problems/{name}"
    return problems.page(name)


# ================================================================ Версия 1 (Т4.Б3.5)

v1.clients = clients
# TODO З1: app.include_router(v1.router) – именно здесь, до передачи запросов: иначе адреса перехватит она


@app.middleware("http")
async def warn_old_clients(request: Request, call_next):
    """З2: на каждый ответ версии 1 – заголовки об устаревании, каждый запрос – в метрику."""
    response = await call_next(request)
    # TODO З2: адрес старый – route = metric_route(адрес), счетчик v1.V1_REQUESTS и заголовки v1.warning_headers
    return response


@app.get(v1.MIGRATION, tags=["Служебное"], summary="Как перейти с версии 1")
def migration() -> dict:
    """Сюда ведет ссылка rel="deprecation" из каждого ответа версии 1."""
    return {"deprecated": v1.DEPRECATED.date(), "sunset": v1.SUNSET.date(),
            "routes": [{"old": old, "new": new, "what": what} for old, (new, what) in v1.SUCCESSORS.items()]}


# ================================================================ Передача запросов сервисам (З2)

@app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
async def proxy(path: str, request: Request):
    request.scope["metric_route"] = metric_route(request.url.path)
    # у участка тоже понятное имя: без этой строки оно было бы POST /api/{path:path} у всех запросов (Т4.Б1.5)
    trace.get_current_span().update_name(f"{request.method} {request.scope['metric_route']}")
    route = find_route(request.url.path)
    if route is None:
        raise HTTPException(status_code=404, detail=f"Адреса {request.url.path} нет")
    service, target = route
    body = await request.body()
    headers = {name: value for name, value in request.headers.items() if name.lower() in FORWARD_HEADERS}
    # await: пока сервис отвечает, цикл событий шлюза обслуживает другие запросы; поток не нужен
    options = {"params": list(request.query_params.multi_items()), "content": body, "headers": headers,
               "timeout": timeout_for(target), "safe": target in SAFE_POSTS}
    if request.method == "POST" and VERSIONED.fullmatch(target):
        response = await ask_model(canary.choose(request.headers.get(CAR_HEADER)), target, options)
    else:
        response = await clients[service].request(request.method, target, **options)
    content = response.content
    # TODO повышенная сложность: есть заголовок API_VERSION, а target – поездка или список поездок версии 2
    # TODO тогда content – это dates.downgrade(response.json(), dates.parse_date(...)), снова превращенный в байты
    return Response(content=content, status_code=response.status_code,
                    headers={k: v for k, v in response.headers.items() if k.lower() in RETURN_HEADERS})
