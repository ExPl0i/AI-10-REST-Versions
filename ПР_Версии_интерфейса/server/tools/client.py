"""Терпимый клиент диспетчерской (Т4.Б3.5, З4). Разбирает ответы версии 2 так, чтобы новые поля и новые значения
его не ломали.

    python server/tools/client.py                     поездки со стенда http://127.0.0.1:8080
    python server/tools/client.py --url http://127.0.0.1:8090/api/v2
"""

import argparse
import datetime
import json
import urllib.request
from dataclasses import dataclass

NAMES = {"active": "идет", "finished": "завершена", "cancelled": "отменена"}


@dataclass
class Trip:
    id: int
    car_id: int
    status: str
    started_at: datetime.datetime
    distance_km: float | None = None
    note: str = ""

    @property
    def status_name(self) -> str:
        return NAMES[self.status]                        # TODO З4: что будет с незнакомым состоянием?

    @property
    def can_finish(self) -> bool:
        return self.status != "finished"                 # TODO З4: а если состояние незнакомое?


def parse_trip(data: dict) -> Trip:
    """Берем только нужные поля. Лишние пропускаем, а без необязательных обходимся."""
    # TODO З4: взять только нужные поля, время разобрать через datetime.datetime.fromisoformat
    return Trip(**data)



def advice(status: int, body: dict) -> str:
    """Что делать с ошибкой. Незнакомый тип – решаем по коду: 4xx исправляем запрос, 5xx повторяем позже."""
    known = {"stale": "прочитать заново", "condition-required": "прислать If-Match", "not-found": "проверить номер"}
    name = str(body.get("type", "")).rpartition("/")[2]
    return known[name]                                   # TODO З4: незнакомый тип – решаем по коду


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8080/api/v2")
    args = parser.parse_args()
    request = urllib.request.Request(args.url + "/trips?limit=10", headers={"User-Agent": "dispatcher/2.0"})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=10) as answer:
        trips = [parse_trip(one) for one in json.load(answer)]
    for trip in trips:
        print(f"{trip.id:>7}  {trip.started_at:%d.%m %H:%M}  {trip.status_name:<10} {trip.distance_km or '–'}")


if __name__ == "__main__":
    main()
