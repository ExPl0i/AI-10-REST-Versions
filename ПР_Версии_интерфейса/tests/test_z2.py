"""З2. Заголовки об устаревании и метрика обращений к версии 1."""

import datetime
import email.utils

import httpx
import pytest


def count(client: str) -> float:
    from prometheus_client import REGISTRY
    return sum(sample.value for metric in REGISTRY.collect() for sample in metric.samples
               if sample.name == "v1_requests_total" and sample.labels["client"] == client)


@pytest.mark.parametrize("path, old_one", [
    ("/api/trips/5", True), ("/api/classify", True), ("/api/v2/trips/5", False), ("/api/health", False),
    ("/health", False), ("/docs", False)])
def test_is_old(path, old_one):
    from gateway.v1 import is_old
    assert is_old(path) is old_one


@pytest.mark.parametrize("agent, name", [
    ("dispatcher/2.1 (Windows)", "dispatcher"), ("Insurance/7", "insurance"), ("curl/8.9", "curl"),
    ("Mozilla/5.0", "other"), ("", "other"), ("x" * 500, "other")])
def test_client_name(agent, name):
    from gateway.v1 import client_name
    assert client_name(agent) == name


def test_headers(old, trip):
    from gateway import v1
    answer = old.get("/api/trips/1")
    assert answer.headers["deprecation"] == f"@{int(v1.DEPRECATED.timestamp())}", "RFC 9745: знак @ и секунды"
    assert email.utils.parsedate_to_datetime(answer.headers["sunset"]) == v1.SUNSET
    assert answer.headers["sunset"].endswith("GMT")
    links = {rel: link["url"] for rel, link in answer.links.items()}
    assert links == {"deprecation": "/api/v2/migration", "successor-version": "/api/v2/trips/1"}


def test_headers_on_errors_too(old, trip):
    """Клиент, который получает одни ошибки, тоже должен узнать о сроке."""
    assert "sunset" in old.get("/api/trips/99").headers


def test_no_successor(old):
    """У рейтинга отчетов замены нет: ссылки successor-version тоже нет, остальное на месте."""
    from gateway.v1 import warning_headers
    headers = warning_headers("/api/reports", "/api/reports")
    assert "successor-version" not in headers["Link"] and "Sunset" in headers


def test_new_version_is_quiet(old, trip):
    answer = old.get("/api/v2/trips/1")
    assert answer.status_code == 200 and not {"deprecation", "sunset"} & set(answer.headers)


def test_warning_comes_before_the_end():
    from gateway import v1
    assert v1.SUNSET - v1.DEPRECATED >= datetime.timedelta(days=90), "партнерам нужно время"


def test_metric(old, trip):
    before, strange = count("dispatcher"), count("other")
    old.get("/api/trips/1", headers={"User-Agent": "dispatcher/2.1"})
    old.get("/api/v2/trips/1", headers={"User-Agent": "dispatcher/2.1"})
    old.get("/api/trips/1", headers={"User-Agent": "neznakomec/1"})
    assert count("dispatcher") == before + 1, "считаются только запросы к версии 1"
    assert count("other") == strange + 1


def test_page_about_the_change(old):
    page = old.get("/api/v2/migration").json()
    assert {one["old"] for one in page["routes"]} >= {"/api/trips/{id}/finish", "/api/cars"}


@pytest.mark.docker
def test_on_the_stand(stand):
    """Старый и новый клиенты работают с одной поездкой через настоящий шлюз."""
    api = httpx.Client(base_url=stand, trust_env=False, timeout=30, headers={"User-Agent": "dispatcher/2.1"})
    api.post("/api/cars", json={"plate": "А001АА42"})
    begun = api.post("/api/trips", json={"car_id": 1})
    assert begun.status_code == 201 and "sunset" in begun.headers
    done = api.post("/api/trips/1/finish", json={"distance_km": 7.5})
    assert done.status_code == 200 and done.json()["frames_count"] == 0
    assert api.get("/api/v2/trips/1").json()["status"] == "finished"
    assert api.get("/api/trips/1/page").json()["trip"]["car_plate"] == "А001АА42"
