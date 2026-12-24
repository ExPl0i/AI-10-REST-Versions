"""Канареечный выпуск модели: дать новой версии часть машин и вернуть все назад, если она работает хуже (Т4.Б2.4, З2).

    python tools/canary.py --share 10                    новая версия получает 10 % машин, программа следит за ней
    python tools/canary.py --share 0                     вернуть все машины основной версии и выйти
    python tools/canary.py --shadow 100                  повышенная сложность: теневой режим
    python tools/canary.py --share 10 --project zhurnal_prod

Числа дает Prometheus, поэтому наблюдение должно быть включено: python infra/setup.py --observe.
"""

import argparse
import sys
import time
from dataclasses import dataclass

from autoscaler import ask_prometheus
from stand import Stand, docker

STABLE, CANARY = "vision", "vision-canary"
SHARE_KEY, SHADOW_KEY = "canary:share", "canary:shadow"
EVERY, WINDOW = 5.0, "30s"                               # как часто проверять; за какое время считать метрики
MIN_REQUESTS = 50                                        # меньше запросов за окно – судить рано
MAX_ERRORS = 0.02                                        # новой версии разрешено на 2 % ошибок больше, чем основной
MAX_SLOWDOWN = 2.0                                       # и быть медленнее не больше чем вдвое
FAST_ENOUGH = 0.1                                        # p95 до 0,1 с устраивает в любом случае


@dataclass(frozen=True)
class Numbers:
    """Показатели одной версии за последнее окно."""
    requests: float                                      # сколько запросов
    errors: float                                        # доля ответов 5xx, 0…1
    p95: float                                           # с


# ================================================================ З2. Правило отката

def numbers(project: str, service: str, ask=ask_prometheus) -> Numbers:
    """Показатели версии по метрикам шлюза model_requests_total и model_request_seconds. Нет данных – нули."""
    where = f'project="{project}",track="{service}"'
    count = ask(f"sum(increase(model_requests_total{{{where}}}[{WINDOW}]))") or 0.0
    failed = ask(f'sum(increase(model_requests_total{{{where},status=~"5.."}}[{WINDOW}]))') or 0.0
    p95 = ask(f"histogram_quantile(0.95, sum by (le) (rate(model_request_seconds_bucket{{{where}}}[{WINDOW}])))")
    return Numbers(count, failed / count if count else 0.0, p95 if p95 and p95 == p95 else 0.0)


def problem(stable: Numbers, canary: Numbers) -> str | None:
    """Причина отката словами или None. Новая версия сравнивается с основной за то же время: если медленно
    отвечают обе, дело не в модели, а в перегрузке или в соседях."""
    if canary.requests < MIN_REQUESTS:
        return None
    if canary.errors > stable.errors + MAX_ERRORS:
        return f"ошибок {canary.errors:.1%}, у основной {stable.errors:.1%}"
    if canary.p95 > FAST_ENOUGH and canary.p95 > stable.p95 * MAX_SLOWDOWN:
        return f"p95 {canary.p95 * 1000:.0f} мс, у основной {stable.p95 * 1000:.0f} мс"
    return None


def step(stand: Stand, ask=ask_prometheus) -> tuple[Numbers, Numbers, str | None]:
    """Один проход: измерить обе версии, решить, при проблеме забрать у новой версии все машины."""
    stable, canary = (numbers(stand.project, service, ask) for service in (STABLE, CANARY))
    reason = problem(stable, canary)
    if reason:
        set_share(stand, 0)
    return stable, canary, reason


# ================================================================ Готовая часть

def set_share(stand: Stand, percent: int, key: str = SHARE_KEY) -> None:
    """Записывает долю в Redis стенда. Шлюз прочитает ее в течение двух секунд."""
    docker("exec", f"{stand.project}-redis-1", "redis-cli", "set", key, str(percent))


def row(stable: Numbers, canary: Numbers) -> str:
    cells = [time.strftime("%H:%M:%S")]
    for one in (stable, canary):
        cells += [f"{one.requests:.0f}", f"{one.errors:.1%}".replace("%", " %"), f"{one.p95 * 1000:.0f} мс"]
    return ("| " + " | ".join(cells) + " |").replace(".", ",")


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Канареечный выпуск модели")
    parser.add_argument("--project", default="zhurnal_proverka", help="имя стенда")
    parser.add_argument("--share", type=int, choices=range(101), metavar="0…100", help="процент машин у новой версии")
    parser.add_argument("--shadow", type=int, choices=range(101), metavar="0…100", help="процент копий запросов")
    parser.add_argument("--seconds", type=float, default=120, help="сколько следить; 0 – не следить")
    args = parser.parse_args()
    stand = Stand(args.project)
    if args.shadow is not None:
        set_share(stand, args.shadow, SHADOW_KEY)
        print(f"теневой режим: новая версия получает копии {args.shadow} % запросов")
    if args.share is None:
        return 0
    set_share(stand, args.share)
    print(f"новая версия получает {args.share} % машин", flush=True)
    if args.share == 0 or args.seconds == 0:             # следить не за чем или не нужно
        return 0
    print("| Время | Основная: запросов | ошибок | p95 | Новая: запросов | ошибок | p95 |\n" + "| --- " * 7 + "|")
    until = time.monotonic() + args.seconds
    while time.monotonic() < until:
        time.sleep(EVERY)
        stable, canary, reason = step(stand)
        print(row(stable, canary), flush=True)
        if reason:
            print(f"откат: {reason}. Все машины снова у основной версии".replace(".", ",", reason.count(".")))
            return 1
    print("за это время новая версия не хуже основной, долю можно увеличить")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        pass
