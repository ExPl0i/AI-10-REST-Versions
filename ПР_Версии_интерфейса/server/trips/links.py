"""Ссылки на связанные ресурсы, формат HAL (Т4.Б3.1, повышенная сложность).

Клиент просит Accept: application/hal+json и получает в ответе поле _links. Адреса снимков и отчета он берет оттуда,
а не складывает из кусков сам: если адрес изменится, клиента переписывать не придется.
"""

from fastapi import Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

HAL = "application/hal+json"
PUBLIC = "/api/v2"


# ================================================================ Повышенная сложность

def trip_links(trip: dict) -> dict:
    """{"self": {"href": ...}, "car": ..., "frames": ..., "report": ...}. Отчет есть только у завершенной поездки."""
    own = f"{PUBLIC}/trips/{trip['id']}"
    links = {"self": own, "car": f"{PUBLIC}/cars/{trip['car_id']}", "frames": f"{own}/frames"}
    if trip["status"] == "finished":
        links["report"] = f"{own}/report"
    return {name: {"href": href} for name, href in links.items()}


# ================================================================ Готовая часть

def represent(request: Request, trip: dict) -> dict:
    """Представление поездки, которое попросил клиент: обычный JSON или HAL со ссылками."""
    return {**trip, "_links": trip_links(trip)} if HAL in request.headers.get("accept", "") else trip


def answer(request: Request, response: Response, trip: dict):
    """Обычный JSON отдает FastAPI. Для HAL ответ собираем сами: у него другой тип и лишнее для TripOut поле."""
    if "_links" not in trip:
        return trip
    headers = {name: response.headers[name] for name in ("etag", "cache-control") if name in response.headers}
    return JSONResponse(jsonable_encoder(trip), media_type=HAL, headers=headers)
