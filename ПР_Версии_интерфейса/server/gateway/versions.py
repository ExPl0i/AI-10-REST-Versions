"""Сравнение двух версий модели: метрики по версиям (Т4.Б2.4, З2) и теневой режим (повышенная сложность).

    observe("vision-canary", "signs-cnn-1.1-stop3", 200, 0.021)     учесть ответ новой версии
    shadow.send(100, response, target, options)                      отправить ей копию запроса
"""

import asyncio
import random

import httpx
from prometheus_client import Counter, Histogram

from common.clients import ServiceUnavailable

# ================================================================ З2. Метрики по версиям

# track – кто отвечал: vision или vision-canary, известно всегда. Версию модели называет ответ, у ошибки ее нет
MODEL_REQUESTS = Counter("model_requests_total", "Ответы версий модели", ["track", "model_version", "status"])
MODEL_SECONDS = Histogram("model_request_seconds", "Время ответа версии модели, с", ["track"],
                          buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5))


def observe(track: str, version: str, status: int, seconds: float) -> None:
    """Один ответ модели: счетчик и длительность."""
    MODEL_REQUESTS.labels(track=track, model_version=version, status=str(status)).inc()
    MODEL_SECONDS.labels(track=track).observe(seconds)


# ================================================================ Повышенная сложность. Теневой режим

SHADOW_ANSWERS = Counter("shadow_answers_total", "Ответы новой версии на копии запросов", ["result"])
LIMIT = 20                                               # больше копий одновременно не посылать: тень не должна мешать


class Shadow:
    """Новая версия получает копию снимка, ее ответ сравнивается с ответом основной и никуда не уходит."""

    def __init__(self, client):
        self.client, self.tasks = client, set()

    def send(self, share: int, response: httpx.Response, target: str, options: dict) -> None:
        """Не ждет: ответ водителю уже готов. Ссылку на задачу нужно хранить, иначе ее может убрать сборщик мусора."""
        if response.status_code != 200 or random.random() * 100 >= share or len(self.tasks) >= LIMIT:
            return
        task = asyncio.create_task(self.compare(response.json()["label"], target, options))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def compare(self, label: int, target: str, options: dict) -> None:
        """Результат – метка result: same, different или failed."""
        try:
            answer = await self.client.request("POST", target, **options)
            if answer.status_code != 200:
                result = "failed"
            else:
                result = "same" if answer.json()["label"] == label else "different"
        except ServiceUnavailable:
            result = "failed"
        SHADOW_ANSWERS.labels(result=result).inc()
