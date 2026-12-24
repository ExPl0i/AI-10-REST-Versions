"""Ошибки версии 2 в едином виде: описание проблемы, RFC 9457 (Т4.Б3.4).

    HTTP/1.1 404 Not Found
    Content-Type: application/problem+json

    {"type": "/api/v2/problems/not-found", "title": "Такого ресурса нет", "status": 404,
     "detail": "Поездки 12 нет", "instance": "/api/v2/trips/12"}

Программа клиента смотрит на type: он не меняется. Человек читает title и detail. Версия 1 отвечает по-прежнему.
"""

import logging

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from common.clients import ServiceUnavailable

logger = logging.getLogger("zhurnal.problems")
MEDIA_TYPE = "application/problem+json"

# Каталог: имя -> (код, что случилось, что делать клиенту). Имя входит в type, поэтому менять его нельзя.
CATALOG = {
    "bad-cursor": (400, "Курсор не подходит", "Начните с первой страницы, без параметра cursor."),
    "not-found": (404, "Такого ресурса нет", "Проверьте адрес. Ресурс могли удалить."),
    "wrong-method": (405, "Такого метода у адреса нет", "Методы адреса перечислены в контракте."),
    "conflict": (409, "Состояние ресурса не допускает этот запрос", "Прочитайте ресурс заново."),
    "plate-taken": (409, "Автомобиль с таким номером уже есть", "Найдите его в списке автомобилей."),
    "car-has-trips": (409, "У автомобиля есть поездки", "Автомобиль с историей не удаляется."),
    "wrong-transition": (409, "Поездку нельзя перевести в это состояние", "Завершенная поездка не начинается снова."),
    "stale": (412, "Ресурс изменился, пока вы его редактировали", "Прочитайте его заново и повторите изменение."),
    "wrong-format": (415, "Формат тела не поддерживается", "Нужный формат – в заголовке Accept-Patch."),
    "invalid-request": (422, "Значения в запросе неверные", "Исправьте поля из списка errors."),
    "key-reused": (422, "Ключ уже использован для другого запроса", "Новому запросу нужен новый ключ."),
    "condition-required": (428, "Изменение без условия не принимается", "Пришлите ETag поездки в заголовке If-Match."),
    "in-progress": (409, "Такой же запрос еще выполняется", "Повторите его через секунду."),
    "internal-error": (500, "Ошибка на нашей стороне", "Сообщите нам request_id: по нему мы найдем запись в журнале."),
    "service-unavailable": (503, "Часть системы не отвечает", "Повторите запрос позже: время – в Retry-After."),
}
# Исключение с кодом, но без имени: так отвечает код, общий с версией 1
BY_STATUS = {400: "bad-cursor", 404: "not-found", 405: "wrong-method", 409: "conflict", 412: "stale",
             415: "wrong-format", 422: "invalid-request", 428: "condition-required", 503: "service-unavailable"}


class Problem(HTTPException):
    """raise Problem("not-found", "Поездки 12 нет"). extra – свои поля, например errors."""
    def __init__(self, name: str, detail: str, headers: dict | None = None, **extra):
        super().__init__(status_code=CATALOG[name][0], detail=detail, headers=headers)
        self.name, self.extra = name, extra


# ================================================================ З1. Описание проблемы

def is_v2(path: str) -> bool:
    return path.removeprefix("/api").startswith("/v2/")


def problem(request: Request, name: str, detail: str, headers: dict | None = None, **extra) -> JSONResponse:
    """Ответ с описанием проблемы. instance – адрес, который видит клиент: у сервиса он без /api, у шлюза с ним."""
    status, title, _ = CATALOG[name]
    return JSONResponse(
        {"type": f"/api/v2/problems/{name}", "title": title, "status": status, "detail": detail,
         "instance": "/api" + request.url.path.removeprefix("/api"), **extra},
        status_code=status, headers=headers, media_type=MEDIA_TYPE)


def fields(errors: list[dict]) -> list[dict]:
    """Ошибки Pydantic -> [{"field": "body.car_id", "message": ...}]. Присланные значения не повторяем."""
    return [{"field": ".".join(str(part) for part in error["loc"]), "message": error["msg"]} for error in errors]


async def on_http_error(request: Request, error: StarletteHTTPException):
    """404, 409 и другие ответы, которые сервис дал сам."""
    if not is_v2(request.url.path):
        return JSONResponse({"detail": error.detail}, status_code=error.status_code, headers=error.headers)
    name = getattr(error, "name", None) or BY_STATUS.get(error.status_code, "internal-error")
    return problem(request, name, str(error.detail), error.headers, **getattr(error, "extra", {}))


async def on_wrong_values(request: Request, error: RequestValidationError):
    """422 от FastAPI: проверка параметров и тела."""
    found = fields(error.errors())
    return problem(request, "invalid-request", "Неверно: " + ", ".join(one["field"] for one in found), errors=found)


async def on_unavailable(request: Request, error: ServiceUnavailable):
    """Сосед не ответил. Какой именно, говорим: в этом нет тайны, а искать причину легче."""
    logger.warning("%s %s: %s", request.method, request.url.path, error,
                   extra={"event": "neighbour_unavailable", "neighbour": error.service})
    if not is_v2(request.url.path):
        return JSONResponse(status_code=503, content={"detail": error.detail, "service": error.service})
    return problem(request, "service-unavailable", error.detail, {"Retry-After": "5"}, service=error.service)


async def on_bug(request: Request, error: Exception):
    """Ошибка в нашем коде. Клиенту – номер запроса, а трассировка остается в журнале."""
    if not is_v2(request.url.path):
        return PlainTextResponse("Internal Server Error", status_code=500)
    return problem(request, "internal-error", "Запрос не выполнен", request_id=request.state.request_id)


# ================================================================ Готовая часть

def install(app: FastAPI) -> None:
    """Подключить обработчики. Вызывает common/service.py, поэтому ошибки одинаковы у всех сервисов и у шлюза."""
    from fastapi.exception_handlers import request_validation_exception_handler

    async def wrong_values(request: Request, error: RequestValidationError):
        if not is_v2(request.url.path):
            return await request_validation_exception_handler(request, error)
        return await on_wrong_values(request, error)

    app.add_exception_handler(StarletteHTTPException, on_http_error)
    app.add_exception_handler(RequestValidationError, wrong_values)
    app.add_exception_handler(ServiceUnavailable, on_unavailable)
    app.add_exception_handler(Exception, on_bug)


def page(name: str) -> dict:
    """Описание типа ошибки: его отдает шлюз по адресу из поля type."""
    if name not in CATALOG:
        raise Problem("not-found", f"Типа ошибки {name} нет")
    status, title, advice = CATALOG[name]
    return {"name": name, "status": status, "title": title, "advice": advice}
