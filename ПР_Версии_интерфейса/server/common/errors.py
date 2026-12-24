"""Описание ответов с ошибками для документа OpenAPI: сам FastAPI их не угадает (Т4.Б3.2, Т4.Б3.4)."""

from common.problems import MEDIA_TYPE

TEXT = {"type": "string"}
SCHEMA = {
    "type": "object",
    "required": ["type", "title", "status", "detail", "instance"],
    "properties": {
        "type": TEXT, "title": TEXT, "status": {"type": "integer"}, "detail": TEXT, "instance": TEXT,
        "errors": {"type": "array", "items": {"type": "object", "required": ["field", "message"],
                                              "properties": {"field": TEXT, "message": TEXT}}},
        "service": TEXT, "request_id": TEXT,
    },
}


def errors(*codes: int) -> dict:
    return {code: {"description": "Описание проблемы", "content": {MEDIA_TYPE: {"schema": SCHEMA}}} for code in codes}
