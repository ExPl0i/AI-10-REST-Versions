"""Поочередное обновление сервиса vision: новая копия рядом, дождаться готовности, убрать одну старую (Т4.Б2.3, З5).

    python tools/rollout.py НОВАЯ_ВЕРСИЯ                             стенд zhurnal_proverka
    python tools/rollout.py НОВАЯ_ВЕРСИЯ --project zhurnal_prod      так вызывает конвейер
    python tools/rollout.py --count --project zhurnal_prod           сколько копий сейчас (не меньше трех)

docker compose up с новой версией остановил бы все копии сразу и запустил бы новые. Пока они загружают модель,
отвечать было бы некому.
"""

import argparse
import sys
import time

from stand import Copy, Stand, StandError

SERVICE, MINIMUM = "vision", 3
READY_SECONDS = 60.0                                     # сколько ждать готовности новой копии
SETTLE_SECONDS = 4.0                                     # за это время шлюз дважды обновит список копий


class RolloutError(Exception):
    pass


# ================================================================ З5. Поочередное обновление

def wait_ready(stand: Stand, name: str, seconds: float = READY_SECONDS) -> bool:
    """Ждет, пока копия станет healthy. False – за seconds секунд не стала, стала unhealthy или пропала."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        health = next((copy.health for copy in stand.copies(SERVICE) if copy.name == name), "нет")
        if health != "starting":
            return health == "healthy"
        time.sleep(0.5)
    return False


def replace_one(stand: Stand, old: Copy, version: str) -> Copy:
    """Меняет одну старую копию на новую. Копий все время не меньше, чем было. Новая не готова – исключение."""
    before = stand.copies(SERVICE)
    stand.scale(SERVICE, len(before) + 1, version)
    new = next(copy for copy in stand.copies(SERVICE) if copy.name not in {one.name for one in before})
    if not wait_ready(stand, new.name):
        stand.remove(new)
        raise RolloutError(f"копия {new.name} версии {version} не стала готовой")
    time.sleep(SETTLE_SECONDS)                           # healthy видит Docker, а запросы раздает шлюз: пусть узнает
    stand.remove(old)
    return new


def rollout(stand: Stand, version: str, say=print) -> int:
    """Меняет все старые копии по одной. Возвращает, сколько поменял."""
    old = [copy for copy in stand.copies(SERVICE) if copy.version != version]
    if old:
        prepare(stand, version)
    changed = []
    for copy in old:
        try:
            new = replace_one(stand, copy, version)
        except RolloutError as error:
            for one in changed:                          # повышенная сложность: вернуть уже замененные
                replace_one(stand, one, copy.version)
            raise RolloutError(f"{error}, на стенде снова версия {copy.version}") from None
        changed.append(new)
        say(f"{time.strftime('%H:%M:%S')}  {copy.name} -> {new.name}")
    return len(changed)


# ================================================================ Готовая часть

def prepare(stand: Stand, version: str) -> None:
    """Таблицы и файл модели новой версии: одноразовые задачи, от которых зависит vision."""
    stand.compose("up", "--no-deps", "vision-tables", "model", version=version)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Поочередное обновление vision")
    parser.add_argument("version", nargs="?", default="")
    parser.add_argument("--project", default="zhurnal_proverka", help="имя стенда")
    parser.add_argument("--count", action="store_true", help="только напечатать число копий")
    args = parser.parse_args()
    stand = Stand(args.project)
    if args.count:
        return print(max(MINIMUM, len(stand.copies(SERVICE))))
    if not args.version:
        parser.error("нужна версия: тег нового образа")
    started = time.monotonic()
    try:
        changed = rollout(stand, args.version, lambda text: print(text, flush=True))
    except (RolloutError, StandError) as error:
        sys.exit(f"Обновление остановлено: {error}")
    print(f"обновлено копий: {changed}, за {time.monotonic() - started:.0f} с")


if __name__ == "__main__":
    main()
