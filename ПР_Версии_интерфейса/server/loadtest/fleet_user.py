"""Готовый сценарий: автопарк из 1000 машин, у каждой свой номер (Т4.Б2.4). Снимок 32 × 32, POST /api/classify.

Запуск из папки ПР_…, стенд уже работает:
    locust -f server/loadtest/fleet_user.py --headless -u 60 -r 60 -t 120s -H http://localhost:8090 --only-summary
Каждую секунду приходит столько снимков, сколько указано в -u, каждый – от случайной машины. Номер машины –
в заголовке X-Car-Id: по нему шлюз выбирает версию модели.
"""

import random

from car_user import PHOTOS, PNG
from locust import FastHttpUser, constant_pacing, task


class FleetUser(FastHttpUser):
    wait_time = constant_pacing(1)

    def on_start(self):
        import gevent
        gevent.sleep(random.random())                      # чтобы снимки не шли залпом раз в секунду

    @task
    def classify(self):
        headers = {**PNG, "X-Car-Id": str(random.randint(1, 1000))}
        self.client.post("/api/classify", data=random.choice(PHOTOS), headers=headers)
