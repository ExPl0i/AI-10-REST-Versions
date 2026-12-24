"""Копии соседнего сервиса: кто есть, кто готов, кому отдать следующий запрос (Т4.Б2.3, З1).

    replicas = Replicas("http://vision:8000")
    await replicas.refresh()             заново узнать адреса копий и спросить у каждой /ready
    replica = replicas.pick()            следующая копия по кругу или None, если отдать запрос некому
    replica.url, replica.breaker         адрес копии и ее собственный предохранитель

Имя vision в сети Docker указывает на все запущенные копии сразу. Но запущенная – не значит готовая: копия попадает
в этот список до того, как загрузит модель, и остается в нем, если зависла. Поэтому адрес из DNS – только кандидат,
а запросы получает тот, кто ответил на /ready и у кого не разомкнут предохранитель.
"""

import asyncio
import itertools
import logging
import socket
import time
import urllib.parse
from dataclasses import dataclass

import httpx

from common.breaker import CircuitBreaker

logger = logging.getLogger("zhurnal.replicas")

REFRESH = 2.0                                            # как часто узнавать список копий, с
READY_TIMEOUT = 1.0                                      # сколько ждать ответа /ready, с


@dataclass
class Replica:
    url: str                                             # http://172.20.0.5:8000
    breaker: CircuitBreaker                              # свой у каждой копии: отказ одной не закрывает остальные
    ready: bool = False


async def dns_lookup(base_url: str) -> set[str]:
    """Адреса всех запущенных копий: {"http://172.20.0.5:8000", ...}. Имени в сети нет – пустое множество."""
    parts = urllib.parse.urlsplit(base_url)
    try:
        found = await asyncio.get_running_loop().getaddrinfo(parts.hostname, parts.port or 80, family=socket.AF_INET,
                                                             type=socket.SOCK_STREAM)
    except socket.gaierror:
        return set()
    return {f"{parts.scheme}://{info[4][0]}:{parts.port or 80}" for info in found}


class ReadyCheck:
    """Спрашивает у копии /ready. Свой клиент: проверка не должна ждать соединения в очереди за запросами."""

    def __init__(self):
        self.http = httpx.AsyncClient(trust_env=False, timeout=READY_TIMEOUT)

    async def __call__(self, url: str) -> bool:
        try:
            return (await self.http.get(url + "/ready")).status_code == 200
        except httpx.TransportError:
            return False


class Replicas:
    """lookup и ready можно подменить: тесты так обходятся без сети, а clock – без ожидания."""

    def __init__(self, base_url: str, lookup=dns_lookup, ready=None, failures: int = 3, reset: float = 10.0,
                 clock=time.monotonic):
        self.base_url, self.lookup, self.ready = base_url, lookup, ready or ReadyCheck()
        self.failures, self.reset, self.clock = failures, reset, clock
        self.known: dict[str, Replica] = {}              # адрес -> копия
        self.turn = itertools.count()                    # чья очередь: 0, 1, 2, ...

    # ============================================================ З1. Список копий

    async def refresh(self) -> None:
        """Узнает адреса копий и у каждой спрашивает /ready, у всех одновременно.

        Новый адрес получает свой предохранитель, пропавший забывается. У знакомой копии предохранитель остается
        прежним: иначе каждое обновление списка прощало бы ей все отказы."""
        urls = sorted(await self.lookup(self.base_url))
        answers = await asyncio.gather(*(self.ready(url) for url in urls))
        known = {}
        for url, ready in zip(urls, answers, strict=True):
            replica = self.known.get(url) or Replica(url, CircuitBreaker(self.failures, self.reset, self.clock, url))
            if replica.ready != ready:
                logger.info("копия %s: %s", url, "готова" if ready else "не готова",
                            extra={"event": "replica_ready" if ready else "replica_not_ready", "replica": url})
            replica.ready = ready
            known[url] = replica
        self.known = known

    def pick(self, skip: set[str] = frozenset()) -> Replica | None:
        """Следующая по кругу готовая копия, предохранитель которой пропускает запрос. skip – адреса, которые этот
        запрос уже пробовал. Не готов никто – берутся все известные: проверка могла не успеть из-за перегрузки."""
        found = [replica for replica in self.known.values() if replica.url not in skip]
        found = [replica for replica in found if replica.ready] or found
        first = next(self.turn)
        for shift in range(len(found)):
            replica = found[(first + shift) % len(found)]
            if replica.breaker.allow():
                return replica
        return None

    # ============================================================ Готовый цикл

    async def watch(self) -> None:
        """Обновляет список, пока работает шлюз. Запускается один раз при его старте."""
        while True:
            try:
                await self.refresh()
            except Exception:                            # список не обновился – работаем с прежним
                logger.exception("список копий не обновлен")
            await asyncio.sleep(REFRESH)
