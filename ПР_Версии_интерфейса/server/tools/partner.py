"""Клиент партнера, построенный по контракту (Т4.Б3.2, повышенная сложность).

    python tools/partner.py --generate build         генератор пишет пакет build/zhurnal_client по openapi/v2.yaml

В пакете есть функция для каждой операции и класс для каждой схемы. Адреса, методы и разбор JSON писать не нужно.
"""

import argparse
import pathlib
import subprocess
import sys
import tempfile

SERVER = pathlib.Path(__file__).resolve().parents[1]


def generate(folder: pathlib.Path) -> None:
    with tempfile.TemporaryDirectory() as temporary:
        settings = pathlib.Path(temporary, "settings.yaml")
        settings.write_text("package_name_override: zhurnal_client\npost_hooks: []\n", encoding="utf-8")
        subprocess.run([sys.executable, "-m", "openapi_python_client", "generate", "--meta", "none", "--overwrite",
                        "--path", str(SERVER / "openapi/v2.yaml"), "--config", str(settings),
                        "--output-path", str(folder / "zhurnal_client")], check=True)


# ================================================================ Повышенная сложность

def active_trips(url: str) -> list[tuple[int, str]]:
    """[(номер поездки, номер машины)] для всех поездок, которые сейчас идут."""
    from zhurnal_client import Client
    from zhurnal_client.api.cars import read_car
    from zhurnal_client.api.trips import list_trips
    from zhurnal_client.models import Status
    client = Client(base_url=url)
    return [(trip.id, read_car.sync(trip.car_id, client=client).plate)
            for trip in list_trips.sync(client=client, status=Status.ACTIVE)]


def finish(url: str, trip_id: int, distance_km: float) -> str | None:
    """Завершает поездку и возвращает ее новое состояние. Поездки нет – None."""
    from zhurnal_client import Client
    from zhurnal_client.api.trips import patch_trip
    from zhurnal_client.models import Status, Trip, TripChange
    change = TripChange(status=Status.FINISHED, distance_km=distance_km)
    answer = patch_trip.sync(trip_id, client=Client(base_url=url), body=change)
    return str(answer.status) if isinstance(answer, Trip) else None


# ================================================================ Готовая часть

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--generate", type=pathlib.Path, required=True, metavar="ПАПКА")
    generate(parser.parse_args().generate)
