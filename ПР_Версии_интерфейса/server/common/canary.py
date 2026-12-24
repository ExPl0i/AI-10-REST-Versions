"""Канареечный выпуск модели: какой машине отвечает новая версия (Т4.Б2.4, З1).

    canary = Canary(redis_url)
    await canary.refresh()               прочитать долю из Redis
    canary.choose("17")                  "vision" или "vision-canary"

Долю меняет программа tools/canary.py: она пишет в Redis число от 0 до 100. Шлюз перечитывает его каждые две
секунды, поэтому и новая доля, и откат действуют без перезапуска.
"""

import asyncio
import hashlib
import logging

import redis.asyncio

logger = logging.getLogger("zhurnal.canary")

STABLE, CANARY = "vision", "vision-canary"               # имена сервисов: основная и новая версия модели
SHARE_KEY, SHADOW_KEY = "canary:share", "canary:shadow"  # проценты в Redis
REFRESH = 2.0                                            # как часто читать доли, с


# ================================================================ З1. Машина -> версия

def bucket(car: str) -> int:
    """Номер машины -> число от 0 до 99, у одной машины всегда одно и то же.

    Встроенная функция hash() не подходит: для строк она в каждом процессе дает разные числа."""
    return int(hashlib.sha256(car.encode()).hexdigest(), 16) % 100


def choose(car: str | None, share: int) -> str:
    """Какой сервис ответит машине, если новая версия получает share процентов машин.
    Номера машины нет – отвечает основная версия."""
    if car and bucket(car) < share:
        return CANARY
    return STABLE


# ================================================================ Готовая часть

def percent(value: str | None) -> int:
    """Число из Redis -> 0…100. Ключа нет или в нем не число – 0: сомневаемся – работает основная версия."""
    return min(100, max(0, int(value))) if value and value.strip().isdigit() else 0


class Canary:
    def __init__(self, redis_url: str):
        self.share, self.shadow = 0, 0
        self.redis = redis.asyncio.from_url(redis_url, decode_responses=True, socket_timeout=1.0,
                                            socket_connect_timeout=1.0)

    def choose(self, car: str | None) -> str:
        return choose(car, self.share)

    async def refresh(self) -> None:
        """Читает доли. Redis недоступен – остаются прежние: выпуск не должен зависеть от него."""
        try:
            share, shadow = await self.redis.mget(SHARE_KEY, SHADOW_KEY)
        except redis.RedisError:
            logger.warning("доля новой версии не прочитана, остается %s %%", self.share)
            return
        share, shadow = percent(share), percent(shadow)
        if share != self.share:
            logger.info("новая версия модели получает %s %% машин", share,
                        extra={"event": "canary_share", "share": share})
        self.share, self.shadow = share, shadow

    async def watch(self) -> None:
        while True:
            await self.refresh()
            await asyncio.sleep(REFRESH)

    async def aclose(self) -> None:
        await self.redis.aclose()
