"""Повышенная сложность Т4.Б3.5: версии по дате, как у Stripe.

Клиент пишет в заголовке Api-Version день, когда сделал свою программу: Api-Version: 2026-12-20. Сервис всегда
собирает самый новый ответ, а потом шаг за шагом возвращает его к виду, который был в тот день. Каждое изменение –
одна маленькая функция. Старые функции никто не трогает, новая добавляется в конец списка.
"""

import datetime
from collections.abc import Callable

from common.problems import Problem


def hide_cancelled(trip: dict) -> dict:
    """10 января 2027 появилось состояние cancelled. До этого поездка была только active или finished."""
    return {**trip, "status": "finished"} if trip.get("status") == "cancelled" else trip


def whole_kilometres(trip: dict) -> dict:
    """1 марта 2027 расстояние стало дробным. До этого отдавали целые километры."""
    distance = trip.get("distance_km")
    return trip if distance is None else {**trip, "distance_km": round(distance)}


CHANGES: list[tuple[datetime.date, Callable[[dict], dict]]] = [
    (datetime.date(2027, 1, 10), hide_cancelled),
    (datetime.date(2027, 3, 1), whole_kilometres),
]


def parse_date(header: str) -> datetime.date:
    try:
        return datetime.date.fromisoformat(header)
    except ValueError:
        raise Problem("invalid-request", "Api-Version – это дата, например 2027-01-15") from None


def downgrade(body, version: datetime.date):
    """Вернуть ответ к виду дня version: изменения новее этого дня отменяются, начиная с последнего."""
    # TODO: список – каждый элемент отдельно
    # TODO: пройти CHANGES с конца; клиент старше изменения (version < day) – применить функцию
    raise NotImplementedError("дат версий еще нет")
