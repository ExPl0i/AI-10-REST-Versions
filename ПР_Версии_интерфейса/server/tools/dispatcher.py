"""Клиент диспетчерской (Т4.Б3.2, З5). Готовый: его написала другая команда по контракту openapi/v2.yaml.

    python tools/dispatcher.py                                         с настоящей системой, http://localhost:8080
    python tools/dispatcher.py --url http://127.0.0.1:8099/api/v2      с заглушкой
"""

import argparse
import json
import random
import urllib.error
import urllib.request

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def call(url: str, method: str = "GET", body: dict | None = None, kind: str = "application/json", tag: str = ""):
    """(код, заголовки, ответ). tag – метка версии, которую меняем (Т4.Б3.4)."""
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(url, data, {"Content-Type": kind} if data else {}, method=method)
    if tag:
        request.add_header("If-Match", tag)
    try:
        with OPENER.open(request, timeout=15) as answer:
            code, headers, text = answer.status, answer.headers, answer.read()
    except urllib.error.HTTPError as error:
        code, headers, text = error.code, error.headers, error.read()
    return code, headers, json.loads(text) if text else None


def workday(url: str) -> list[tuple]:
    """Рабочий день диспетчера. Для каждого шага: что делали, код, поля ответа и их типы."""
    steps, tags = [], {}

    def step(what, path, *args):
        code, headers, body = call(url + path, *args)
        one = body[0] if isinstance(body, list) and body else body
        fields = {name: type(value).__name__ for name, value in (one or {}).items()} if code < 400 else {}
        steps.append((what, code, bool(headers.get("Location")), fields))
        tags[what] = headers.get("ETag") or ""
        return body

    plate = f"Т{random.randrange(1000):03}ЕС{random.randrange(1000):03}"
    car = step("новая машина", "/cars", "POST", {"plate": plate, "model": "ГАЗель"})
    step("список машин", "/cars")
    trip = step("поездка началась", "/trips", "POST", {"car_id": car["id"], "note": "утро"})
    step("поездка без машины", "/trips", "POST", {"note": "утро"})
    step("активные поездки", "/trips?status=active")
    step("поездка открыта", f"/trips/{trip['id']}")
    step("поездка завершена", f"/trips/{trip['id']}", "PATCH", {"status": "finished", "distance_km": 12.5},
         "application/merge-patch+json", tags["поездка открыта"])
    step("поездка удалена", f"/trips/{trip['id']}", "DELETE")
    return steps


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8080/api/v2")
    for what, code, location, fields in workday(parser.parse_args().url):
        print(f"{what:<20} {code}  {'Location ' if location else ''}{', '.join(fields)}")
