"""Шлюз и копии распознавания: список готовых копий, повтор на другой копии, сводка, телеметрия. Сети здесь нет."""

import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient

from common.replicas import Replicas
from gateway import app as gateway

ONE, TWO, THREE = (f"http://10.0.0.{n}:8000" for n in (1, 2, 3))


class Net:
    """Вместо DNS и /ready: какие адреса есть и какие из них готовы. dead – не принимают соединений."""
    def __init__(self):
        self.urls, self.waiting, self.dead, self.asked = [ONE, TWO, THREE], set(), set(), []

    async def lookup(self, base_url: str) -> set[str]:
        return set(self.urls)

    async def ready(self, url: str) -> bool:
        return url not in self.waiting

    def answer(self, request: httpx.Request) -> httpx.Response:
        copy = f"{request.url.scheme}://{request.url.host}:{request.url.port}"
        self.asked.append(copy)
        if copy in self.dead:
            raise httpx.ConnectError("нет соединения")
        body = {"label": 0, "version": "abc", "model_version": "signs-1"}
        return httpx.Response(200, json=body, headers={"X-Model-Version": "signs-1", "X-Secret": "42"})


@pytest.fixture
def net():
    return Net()


@pytest.fixture
def replicas(net):
    found = Replicas("http://vision:8000", lookup=net.lookup, ready=net.ready)
    asyncio.run(found.refresh())
    return found


def test_copies_in_turn(replicas):
    assert [replicas.pick().url for _ in range(4)] == [ONE, TWO, THREE, ONE]


def test_waiting_copy_gets_nothing(net, replicas):
    net.waiting = {TWO}
    asyncio.run(replicas.refresh())
    assert {replicas.pick().url for _ in range(6)} == {ONE, THREE}


def test_vanished_copy_is_forgotten(net, replicas):
    old = replicas.known[ONE]
    net.urls = [ONE, THREE]
    asyncio.run(replicas.refresh())
    assert set(replicas.known) == {ONE, THREE} and replicas.known[ONE] is old


@pytest.fixture
def client(net, replicas, monkeypatch):
    """Шлюз, в котором все соседи – это сеть net."""
    for one in gateway.clients.values():
        monkeypatch.setattr(one, "http", httpx.AsyncClient(transport=httpx.MockTransport(net.answer),
                                                           base_url="http://10.0.0.9:8000"))
        monkeypatch.setattr(one, "base_delay", 0.001)
    monkeypatch.setattr(gateway.clients["vision"], "replicas", replicas)
    monkeypatch.setattr(gateway.canary, "choose", lambda *_: "vision")
    return TestClient(gateway.app)


def test_dead_copy_is_not_seen_by_driver(net, client):
    net.dead = {ONE}
    codes = [client.post("/api/classify", content=b"x").status_code for _ in range(3)]
    assert codes == [200, 200, 200] and ONE in net.asked


def test_no_copies_is_503(net, client):
    net.dead = {ONE, TWO, THREE}
    assert client.post("/api/classify", content=b"x").status_code == 503


def test_only_known_headers_leave(client):
    answer = client.post("/api/classify", content=b"x")
    assert answer.headers["x-model-version"] == "signs-1" and "x-secret" not in answer.headers


def test_health_counts_copies(client):
    found = client.get("/api/health").json()
    assert found["status"] == "ok" and found["copies"] == {"vision": 3} and found["model_version"] == "signs-1"


def test_telemetry(client):
    with client.websocket_connect("/api/trips/5/telemetry?count=3&interval=0.01") as socket:
        assert len([socket.receive_json() for _ in range(3)]) == 3
