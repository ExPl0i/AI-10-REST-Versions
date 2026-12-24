"""Страницы списка поездок (Т4.Б3.3): фильтры, сортировка, два способа деления на страницы.

    offset_page    смещение: «пропусти 100, дай 50». Просто, но медленно на дальних страницах и с повторами
    cursor_page    курсор: «дай 50 после вот этой строки». Нужен индекс по полю сортировки и номеру
"""

from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from common.pages import MAX_LIMIT

MAX_ID = 2**31 - 1
COLUMNS = "id, car_id, status, started_at, finished_at, distance_km::float AS distance_km, note"

# Белый список: имя поля в запросе -> выражение SQL и его тип. Другого в ORDER BY попасть не может.
SORTS = {
    "started_at": ("started_at", "timestamptz"),
    "id": ("id", "bigint"),
    "distance_km": ("COALESCE(distance_km, 0)", "numeric"),
}


class TripQuery(BaseModel):
    """Параметры GET /v2/trips. Незнакомый параметр – 422: опечатка в имени фильтра не должна молча показать все."""
    model_config = ConfigDict(extra="forbid")

    car_id: int | None = Field(default=None, ge=1, le=MAX_ID, description="Только поездки этого автомобиля")
    status: Literal["active", "finished", "cancelled"] | None = Field(default=None, description="Состояние")
    started_from: AwareDatetime | None = Field(default=None, description="Началась не раньше")
    started_to: AwareDatetime | None = Field(default=None, description="Началась раньше")
    min_distance_km: float | None = Field(default=None, ge=0, le=2000, description="Проехала не меньше, км")
    sort: Literal["started_at", "-started_at", "id", "-id", "distance_km", "-distance_km"] = Field(
        default="-started_at", description="Поле сортировки, минус – по убыванию")
    limit: Annotated[int, Field(ge=1, le=MAX_LIMIT, description="Сколько поездок на странице")] = 50
    cursor: str | None = Field(default=None, max_length=300, description="Откуда продолжить: из заголовка Link")


# ================================================================ З1. Смещение

def offset_page(conn, limit: int, offset: int) -> list[dict]:
    """Страница поездок, новые сначала: пропустить offset, отдать limit."""
    return conn.execute(f"SELECT {COLUMNS} FROM trips ORDER BY started_at DESC, id DESC LIMIT %s OFFSET %s",
                        [limit, offset]).fetchall()


# ================================================================ З4. Фильтры

def conditions(query: TripQuery) -> tuple[list[str], dict]:
    """(условия SQL, параметры). Значения клиента идут только параметрами, в текст запроса они не попадают."""
    rules = {
        "car_id": "car_id = %(car_id)s", "status": "status = %(status)s",
        "started_from": "started_at >= %(started_from)s", "started_to": "started_at < %(started_to)s",
        "min_distance_km": "distance_km >= %(min_distance_km)s",
    }
    given = {name: value for name in rules if (value := getattr(query, name)) is not None}
    return [rules[name] for name in given], given


# ================================================================ З3. Курсор

def cursor_page(conn, query: TripQuery, after: dict | None = None) -> tuple[list[dict], dict | None, dict | None]:
    """(поездки, место для следующей страницы, место для предыдущей). Следующей или предыдущей нет – None.

    after – место из курсора: {"value": значение поля сортировки, "id": номер, "back": читаем назад}.
    Сравниваются пары (значение, номер): у нескольких поездок время начала бывает одинаковым."""
    name = query.sort.removeprefix("-")
    expression, kind = SORTS[name]
    back = bool(after and after["back"])
    descending = query.sort.startswith("-") != back      # назад – тот же список, прочитанный в обратную сторону
    order, compare = ("DESC", "<") if descending else ("ASC", ">")
    where, params = conditions(query)
    if after:
        where.append(f"({expression}, id) {compare} (%(value)s::{kind}, %(last)s)")
        params |= {"value": after["value"], "last": after["id"]}
    rows = conn.execute(f"""SELECT {COLUMNS}, ({expression})::text AS place FROM trips
                            WHERE {" AND ".join(where) or "TRUE"}
                            ORDER BY {expression} {order}, id {order} LIMIT %(limit)s""",
                        {**params, "limit": query.limit + 1}).fetchall()
    more = len(rows) > query.limit                       # лишняя строка: страница в эту сторону не последняя
    rows = rows[:query.limit]
    if back:
        rows.reverse()
    places = [{"value": row.pop("place"), "id": row["id"]} for row in rows]
    has_next, has_previous = (True, more) if back else (more, after is not None)
    return (rows, places[-1] | {"back": False} if rows and has_next else None,
            places[0] | {"back": True} if rows and has_previous else None)
