"""Курсоры и ссылки на соседние страницы (Т4.Б3.3). Нужны сервисам trips и vision.

Курсор – место, до которого клиент дочитал: значение поля сортировки и номер последней строки. Клиент возвращает его
как есть. Чтобы он не разбирал и не менял курсор, данные закодированы base64url и подписаны:

    eyJpZCI6IDV9.3f1c0a9be27d5e60        данные.подпись
"""

import base64
import hashlib
import hmac
import json
from urllib.parse import urlencode

from fastapi import Request

from common.problems import Problem
from config import settings

MAX_LIMIT = 100                                          # больше строк за один запрос не отдаем


class BadCursor(ValueError):
    """Курсор испорчен или подписан не нами."""


# ================================================================ З3. Подписанный курсор

def sign(text: str) -> str:
    return hmac.new(settings.cursor_key.encode(), text.encode(), hashlib.sha256).hexdigest()[:16]


def pack(data: dict) -> str:
    """Данные -> курсор."""
    text = base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")
    return f"{text}.{sign(text)}"


def unpack(cursor: str) -> dict:
    """Курсор -> данные. Подпись не сошлась – BadCursor. Сначала подпись, потом разбор: чужим данным не верим."""
    text, _, signature = cursor.partition(".")
    if not hmac.compare_digest(sign(text).encode(), signature.encode()):
        raise BadCursor("подпись не сошлась")
    return json.loads(base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)))


# ================================================================ Готовая часть

def read_cursor(cursor: str | None, **expected) -> dict | None:
    """Данные курсора или ответ 400. expected – что в курсоре обязано совпасть с запросом: сортировка, поездка."""
    if cursor is None:
        return None
    try:
        data = unpack(cursor)
    except BadCursor:
        raise Problem("bad-cursor", "Курсор испорчен. Начните с первой страницы") from None
    if any(data.get(name) != value for name, value in expected.items()):
        raise Problem("bad-cursor", "Курсор от другого запроса. Начните с первой страницы")
    return data


def link(request: Request, cursor: str, rel: str) -> str:
    """Ссылка для заголовка Link (RFC 8288): те же параметры запроса и новый курсор. Адрес относительный: сервис не
    знает, под каким адресом его видит клиент, а клиент подставит начало сам."""
    others = [(name, value) for name, value in request.query_params.multi_items() if name != "cursor"]
    return f'<?{urlencode([*others, ("cursor", cursor)])}>; rel="{rel}"'
