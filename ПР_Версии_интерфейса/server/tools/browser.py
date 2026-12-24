"""Клиент с кэшем, как в браузере (Т4.Б3.4, З5). Готовый: он понимает Cache-Control и ETag.

    python server/tools/browser.py --new         начать поездку с 20 снимками, завершить ее и открыть страницу трижды
    python server/tools/browser.py --trip 12     то же с готовой поездкой

Страница поездки в версии 2 – это поездка, отчет, паспорт модели, список снимков и сами файлы.
"""

import argparse
import json
import pathlib
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


@dataclass
class Copy:
    body: bytes
    tag: str
    until: float                                         # до этого времени можно не спрашивать


def lifetime(cache_control: str) -> float:
    """Сколько секунд копию можно брать не спрашивая. no-cache и отсутствие заголовка – ни секунды."""
    found = re.search(r"max-age=(\d+)", cache_control)
    return float(found[1]) if found and "no-cache" not in cache_control else 0.0


class Browser:
    def __init__(self, clock=time.time):
        self.clock, self.copies = clock, {}
        self.reset()

    def reset(self) -> None:
        self.requests = self.not_modified = self.bytes = 0

    def get(self, url: str) -> bytes | None:
        """Тело ответа: из своей копии или по сети. Ресурса нет – None."""
        copy = self.copies.get(url)
        if copy and self.clock() < copy.until:
            return copy.body                             # свежая копия: запроса нет совсем
        request = urllib.request.Request(url, headers={"If-None-Match": copy.tag} if copy and copy.tag else {})
        self.requests += 1
        try:
            with OPENER.open(request, timeout=30) as answer:
                body, headers = answer.read(), answer.headers
        except urllib.error.HTTPError as error:
            if error.code != 304:
                return None
            self.not_modified += 1
            body, headers = copy.body, error.headers
        else:
            self.bytes += len(body)
        cache = headers.get("Cache-Control") or ""
        if "no-store" not in cache:
            self.copies[url] = Copy(body, headers.get("ETag") or "", self.clock() + lifetime(cache))
        return body

    def open_trip(self, api: str, trip: int) -> int:
        """Загрузить страницу поездки. Возвращает число снимков."""
        for path in (f"/trips/{trip}", f"/trips/{trip}/report", "/model"):
            self.get(api + path)
        frames = json.loads(self.get(f"{api}/trips/{trip}/frames?limit=100") or b"[]")
        for frame in frames:
            self.get(f"{api}/frames/{frame['id']}/image")
        return len(frames)


def visits(api: str, trip: int, times: int = 3) -> list[tuple[int, int, int, float]]:
    """[(запросов, из них 304, байт, мс)] для каждого открытия страницы."""
    browser, found = Browser(), []
    for _ in range(times):
        browser.reset()
        began = time.perf_counter()
        browser.open_trip(api, trip)
        found.append((browser.requests, browser.not_modified, browser.bytes, (time.perf_counter() - began) * 1000))
    return found


def new_trip(api: str) -> int:
    """Завершенная поездка с 20 снимками и отчетом. Возвращает ее номер."""
    def call(path: str, method: str = "GET", body: bytes | None = None, kind: str = "application/json", tag: str = ""):
        headers = {"Content-Type": kind} | ({"If-Match": tag} if tag else {})
        request = urllib.request.Request(api + path, body, headers, method=method)
        with OPENER.open(request, timeout=30) as answer:
            return json.load(answer), answer.headers.get("ETag") or ""

    car, _ = call("/cars", "POST", json.dumps({"plate": f"К{int(time.time()) % 1000:03}ЕШ42"}).encode())
    trip = call("/trips", "POST", json.dumps({"car_id": car["id"]}).encode())[0]["id"]
    for file in sorted((pathlib.Path(__file__).parents[1] / "data/batch_20").glob("*.png")):
        call(f"/trips/{trip}/frames", "POST", file.read_bytes(), "image/png")
    done = json.dumps({"status": "finished", "distance_km": 12.5}).encode()
    call(f"/trips/{trip}", "PATCH", done, "application/merge-patch+json", call(f"/trips/{trip}")[1])
    for _ in range(60):                                  # отчет собирает фоновый обработчик
        try:
            call(f"/trips/{trip}/report")
            return trip
        except urllib.error.HTTPError:
            time.sleep(0.5)
    raise SystemExit("отчет не появился за 30 секунд")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8090/api/v2")
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--trip", type=int, help="номер поездки")
    which.add_argument("--new", action="store_true", help="подготовить поездку с 20 снимками")
    args = parser.parse_args()
    trip = args.trip or new_trip(args.url)
    print("| Открыли | Запросов | Из них 304 | Байт | мс |\n| --- | --- | --- | --- | --- |")
    for number, (requests, same, size, spent) in enumerate(visits(args.url, trip), 1):
        print(f"| {number} | {requests} | {same} | {size} | {spent:.0f} |")
