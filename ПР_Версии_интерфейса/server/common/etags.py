"""Метки версии ресурса, ETag, и условные запросы (Т4.Б3.4).

    чтение     If-None-Match: "a1b2"    у меня есть эта версия, пришли, если она устарела     -> 304 или 200
    изменение  If-Match: "a1b2"         я менял эту версию, не принимай, если она устарела    -> 412 или 200
"""

import hashlib
import json

from fastapi import Request, Response
from fastapi.encoders import jsonable_encoder

# ================================================================ З3. Метка

def etag(data) -> str:
    """Сильная метка: одинаковое содержимое – одинаковая метка, любое изменение – другая. Кавычки – часть значения."""
    if not isinstance(data, bytes):
        data = json.dumps(jsonable_encoder(data), sort_keys=True).encode()
    return f'"{hashlib.sha256(data).hexdigest()[:16]}"'


def matches(header: str | None, tags: set[str], strong: bool = False) -> bool:
    """Есть ли в заголовке одна из меток. Меток бывает несколько, через запятую; * подходит к любой.

    W/"a1b2" – слабая метка: «почти то же самое». Для чтения этого хватает, для изменения (strong) – нет."""
    found = {one.strip() for one in (header or "").split(",")}
    if "*" in found:
        return True
    return bool(tags & (found if strong else {one.removeprefix("W/") for one in found}))


def tagged(request: Request, response: Response, data, cache: str = "private, no-cache") -> Response | None:
    """Ставит ETag и Cache-Control. Копия клиента не устарела – возвращает готовый ответ 304, иначе None:

        return tagged(request, response, trip) or trip

    no-cache не запрещает хранить копию. Он велит спрашивать перед каждым использованием, не устарела ли она."""
    headers = {"ETag": etag(data), "Cache-Control": cache}
    if matches(request.headers.get("if-none-match"), {headers["ETag"]}):
        return Response(status_code=304, headers=headers)
    response.headers.update(headers)
    return None
