"""Сдвиг данных: похожи ли сегодняшние снимки на те, на которых модель проверяли (Т4.Б2.4, З3).

Запуск из папки server (проверочный стенд уже работает):
    python tools/drift.py data/day_200              пакет дневных снимков
    python tools/drift.py data/night_200            ночной пакет

Программа отправляет снимки шлюзу, собирает уверенность ответов и сравнивает ее с эталоном – уверенностью на
снимках, по которым модель принимали (data/reference_confidence.json). Правильные ответы для этого не нужны:
в эксплуатации их нет, никто не подписывает снимки с дороги.
"""

import argparse
import collections
import json
import math
import pathlib
import sys

FOLDER = pathlib.Path(__file__).resolve().parents[1]
REFERENCE = FOLDER / "data" / "reference_confidence.json"
BINS = (0.0, 0.5, 0.7, 0.8, 0.9, 0.95, 1.0)              # границы интервалов уверенности
SMALL, LARGE = 0.1, 0.25                                 # общепринятые границы: сдвига нет, сдвиг большой
EMPTY = 0.001                                            # доля пустого интервала: логарифм нуля не существует


# ================================================================ З3. Индекс стабильности

def shares(values: list[float], bins=BINS) -> list[float]:
    """Какая доля значений попала в каждый интервал [bins[i], bins[i + 1]). Последний интервал включает правый край.
    Пустой интервал получает EMPTY."""
    counts = [0] * (len(bins) - 1)
    for value in values:
        for i in range(len(counts)):
            if bins[i] <= value < bins[i + 1] or (i == len(counts) - 1 and value == bins[-1]):
                counts[i] += 1
    return [max(count / len(values), EMPTY) for count in counts]


def psi(expected: list[float], actual: list[float], bins=BINS) -> float:
    """Индекс стабильности распределения: сумма (a - e) · ln(a / e) по интервалам, e и a – доли."""
    pairs = zip(shares(expected, bins), shares(actual, bins), strict=True)
    return sum((a - e) * math.log(a / e) for e, a in pairs)


def verdict(value: float) -> str:
    """Словами: "сдвига нет" (меньше 0,1), "сдвиг заметен" (до 0,25) или "сдвиг большой"."""
    if value < SMALL:
        return "сдвига нет"
    return "сдвиг заметен" if value <= LARGE else "сдвиг большой"


# ================================================================ Готовая часть

def classify(folder: pathlib.Path, api: str) -> list[dict]:
    import httpx

    with httpx.Client(base_url=api, timeout=10, trust_env=False) as client:
        answers = [client.post("/api/classify", content=path.read_bytes(), headers={"Content-Type": "image/png"})
                   for path in sorted(folder.glob("*.png"))]
    if not answers:
        sys.exit(f"в папке {folder} нет снимков PNG")
    return [answer.raise_for_status().json() for answer in answers]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=pathlib.Path)
    parser.add_argument("--api", default="http://127.0.0.1:8090")
    args = parser.parse_args()
    expected = json.loads(REFERENCE.read_text(encoding="utf-8"))
    answers = classify(args.folder, args.api)
    actual = [answer["confidence"] for answer in answers]
    print("| Уверенность | Эталон | Сейчас |\n| --- | --- | --- |")
    for low, high, e, a in zip(BINS, BINS[1:], shares(expected), shares(actual), strict=False):
        print(f"| {low:g}–{high:g} | {e * 100:.1f} % | {a * 100:.1f} % |".replace(".", ","))
    value = psi(expected, actual)
    print(f"\nPSI = {value:.3f}: {verdict(value)}. Снимков: {len(actual)}".replace(".", ",", 1))
    signs = collections.Counter(answer["label_name"] for answer in answers)
    print("Чаще всего модель отвечает:", ", ".join(f"{name} – {count}" for name, count in signs.most_common(3)))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
