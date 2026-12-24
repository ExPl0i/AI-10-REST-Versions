"""Помощники тестов практической работы. Менять не нужно.

Тесты вызывают сервис поездок прямо здесь, на этом компьютере, а база и Redis работают в Docker: их поднимает сам тест
(server/tests/compose.db.yaml, порты 15432 и 16379). После тестов они остаются, чтобы следующий запуск был быстрым:
    docker compose -f server/tests/compose.db.yaml down        остановить их
Метка docker – тест поднимает весь проверочный стенд zhurnal_proverka (порт 8090) из вашей папки server.
"""

import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import httpx
import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SERVER, ANSWERS = ROOT / "server", ROOT / "ответы.md"
PORT, PROJECT = 8090, "zhurnal_proverka"
os.environ["DATABASE_URL"] = "postgresql://zhurnal:zhurnal_test_pw@127.0.0.1:15432/zhurnal_test"
os.environ["REDIS_URL"] = "redis://127.0.0.1:16379/0"
sys.path[:0] = [str(SERVER), str(SERVER / "tools"), str(ROOT / "infra")]
sys.dont_write_bytecode = True

import local_stand  # noqa: E402


def pytest_collection_modifyitems(config, items):
    """Повышенная сложность – только по просьбе: pytest -m extra."""
    if "extra" not in (config.option.markexpr or ""):
        config.hook.pytest_deselected(items=[item for item in items if "extra" in item.keywords])
        items[:] = [item for item in items if "extra" not in item.keywords]


def secret(text: str) -> str:
    """Ключ к таблице хранится хешем: подсмотреть в нем ответ нельзя, а сравнить можно."""
    return hashlib.sha256(f"zhurnal:{text}".encode()).hexdigest()[:10]


# ================================================================ Таблицы в ответы.md

def filled(header: str, columns: int) -> list[list[str]]:
    """Заполненные строки таблицы файла ответы.md, первая ячейка заголовка которой начинается со слова header."""
    rows, inside = [], False
    for line in ANSWERS.read_text(encoding="utf-8").splitlines():
        cells = [cell.strip().strip("`").strip() for cell in line.strip().strip("|").split("|")]
        if not line.lstrip().startswith("|"):
            inside = False
        elif cells[0].startswith(header):
            inside = True
        elif inside and not re.fullmatch(r"[-: ]+", cells[0] or "-") and len(cells) >= columns and all(cells[:columns]):
            rows.append(cells)
    if not rows:
        pytest.fail(f"таблица «{header}…» в файле ответы.md не заполнена", pytrace=False)
    return rows


# ================================================================ База, Redis и сервис поездок

@pytest.fixture(scope="session")
def base():
    done = subprocess.run(["docker", "compose", "-f", str(SERVER / "tests/compose.db.yaml"), "up", "-d", "--wait"],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    if done.returncode:
        pytest.fail("база для тестов не запустилась, Docker работает?\n" + done.stderr[-800:], pytrace=False)
    import db
    db.init_db(os.environ["DATABASE_URL"])


def query(sql: str, params=None) -> list[dict]:
    import psycopg
    from psycopg.rows import dict_row
    with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row, autocommit=True) as conn:
        cursor = conn.execute(sql, params)
        return cursor.fetchall() if cursor.description else []


@pytest.fixture(scope="session")
def app(base):
    from fastapi.testclient import TestClient
    from trips.app import app as trips_app
    with TestClient(trips_app) as http:
        yield http


@pytest.fixture
def api(app, monkeypatch):
    """Сервис поездок с пустой базой. Соседи отвечают, что удалили все, о чем их просили: api.deleted."""
    import redis
    from trips import routes
    query("TRUNCATE trips.outbox, trips.idempotency_keys, trips.trips, trips.cars RESTART IDENTITY CASCADE")
    redis.Redis.from_url(os.environ["REDIS_URL"]).flushdb()
    app.deleted = []
    monkeypatch.setattr(routes.vision, "delete_trip_frames", lambda trip: app.deleted.append(("frames", trip)))
    monkeypatch.setattr(routes.reports, "delete_report", lambda trip: app.deleted.append(("report", trip)))
    return app


@pytest.fixture(scope="session")
def service(app):
    """Адрес сервиса поездок, запущенного здесь: http://127.0.0.1:.../v2. База настоящая, соседи подставные."""
    import uvicorn
    from trips import routes
    from trips.app import app as trips_app
    routes.vision.delete_trip_frames = routes.reports.delete_report = lambda trip: None
    server = uvicorn.Server(uvicorn.Config(trips_app, host="127.0.0.1", port=0, log_level="critical", lifespan="off"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}/v2"
    server.should_exit = True


@pytest.fixture(scope="session")
def stub():
    """Адрес вашей заглушки."""
    import stub as module
    server = module.serve(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}/api/v2"
    server.shutdown()


@pytest.fixture
def many(api):
    """many(35): столько поездок у двух машин. У пяти подряд время начала одинаковое, четные завершены."""
    def create(count: int) -> None:
        query("INSERT INTO trips.cars (plate) VALUES ('А001АА42'), ('В002ВВ42')")
        query("""INSERT INTO trips.trips (car_id, started_at, finished_at, status, distance_km)
                 SELECT 1 + n %% 2, timestamptz '2026-12-01 08:00+00' + (n / 5) * interval '1 hour',
                        CASE WHEN n %% 2 = 0 THEN now() END, CASE WHEN n %% 2 = 0 THEN 'finished' ELSE 'active' END,
                        CASE WHEN n %% 2 = 0 THEN 1 + n %% 7 END
                 FROM generate_series(1, %s) n""", [count])
    return create


MERGE_PATCH = {"Content-Type": "application/merge-patch+json"}


@pytest.fixture
def old(api, monkeypatch):
    """Шлюз с вашим переходником. За ним настоящий сервис поездок с базой, а vision отвечает готовыми числами.
    old.seen – какие запросы шлюз отправил сервису поездок."""
    from fastapi.testclient import TestClient
    from gateway import app as gateway
    from trips import routes
    monkeypatch.setattr(routes.vision, "trip_stats", lambda trip: {"frames_count": 3, "last_sign": "Стоп"})
    seen = []

    async def remember(request: httpx.Request):
        seen.append(f"{request.method} {request.url.path}")

    def vision(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"frames_count": 3, "last_sign": "Стоп"})

    for name, transport in (("trips", httpx.ASGITransport(api.app, raise_app_exceptions=False)),
                            ("vision", httpx.MockTransport(vision))):
        client = gateway.clients[name]
        hooks = {"request": [remember]} if name == "trips" else {}
        monkeypatch.setattr(client, "http", httpx.AsyncClient(transport=transport, base_url="http://neighbour",
                                                              event_hooks=hooks))
        monkeypatch.setattr(client, "replicas", None)
        monkeypatch.setattr(client, "breaker", None)
        monkeypatch.setattr(client, "base_delay", 0.001)
    http = TestClient(gateway.app)
    http.seen = seen
    return http


@pytest.fixture
def trip(old) -> dict:
    """Активная поездка номер 1 машины номер 1, начатая клиентом версии 1."""
    old.post("/api/cars", json={"plate": "А001АА42"})
    return old.post("/api/trips", json={"car_id": 1, "note": "утро"}).json()


def links(answer) -> dict[str, str]:
    """{"next": "?limit=...", "prev": "?..."} из заголовка Link."""
    return {rel: target for target, rel in re.findall(r'<([^>]*)>; *rel="([^"]+)"', answer.headers.get("link", ""))}


def read_all(api, path: str) -> list[dict]:
    """Обойти список по ссылкам next."""
    found, target = [], path
    while target:
        answer = api.get(target)
        assert answer.status_code == 200, answer.text
        found += answer.json()
        following = links(answer).get("next")
        target = path.partition("?")[0] + following if following else None
        assert len(found) < 10_000, "список не кончается: ссылка next ведет по кругу"
    return found


MERGE = {"Content-Type": "application/merge-patch+json"}


@pytest.fixture(scope="session")
def contract():
    import contract as module
    return module


# ================================================================ Проверочный стенд

@pytest.fixture(scope="session")
def stand():
    """Адрес стенда из вашей папки server."""
    local_stand.delete()
    try:
        local_stand.up()
        yield f"http://127.0.0.1:{PORT}"
    except local_stand.StandError as error:
        pytest.fail(str(error), pytrace=False)
    finally:
        local_stand.delete()


def call(url: str, method: str = "GET", body=None, headers: dict | None = None) -> tuple[int, dict, object]:
    """(код, заголовки, ответ) – запрос к стенду."""
    data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
    request = urllib.request.Request(url, data, {"Content-Type": "application/json"} | (headers or {}), method=method)
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=30) as answer:
            text, code, found = answer.read(), answer.status, answer.headers
    except urllib.error.HTTPError as error:
        text, code, found = error.read(), error.code, error.headers
    return code, found, json.loads(text) if text else None


def wait_for(check, seconds: float, what: str) -> None:
    began = time.monotonic()
    while not check():
        if time.monotonic() - began > seconds:
            pytest.fail(f"за {seconds} с не дождались: {what}", pytrace=False)
        time.sleep(0.5)
