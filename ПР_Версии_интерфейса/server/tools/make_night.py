"""Готовая программа: как сделаны пакеты data/day_200 и data/night_200 (Т4.Б2.4). Запускать ее не нужно.

    python tools/make_night.py            из data/batch_500.zip: 200 снимков днем и они же ночью

Ночной снимок – дневной, но вдвое темнее, синее и с шумом: так снимает камера, которой не хватает света.
Остальные 300 снимков набора – приемка модели, по ним построен эталон data/reference_confidence.json.
"""

import csv
import io
import pathlib
import random
import zipfile

import numpy as np
from PIL import Image

DATA = pathlib.Path(__file__).resolve().parents[1] / "data"
LIGHT, NOISE, COLOR = 0.55, 3, (0.9, 0.95, 1.1)            # яркость, шум, красный-зеленый-синий


def split(archive: zipfile.ZipFile) -> tuple[list[str], list[str]]:
    """Имена снимков: 300 для приемки модели и 200 для дневного пакета. Выбор случайный, но всегда одинаковый."""
    names = sorted(name for name in archive.namelist() if name.endswith(".png"))
    random.Random(7).shuffle(names)
    return sorted(names[:300]), sorted(names[300:])


def night(photo: bytes, seed: int) -> bytes:
    rng = np.random.default_rng(seed)
    pixels = np.asarray(Image.open(io.BytesIO(photo)).convert("RGB"), dtype=float)
    pixels = pixels * LIGHT * rng.uniform(0.8, 1.2) * COLOR + rng.normal(0, NOISE, pixels.shape)
    buffer = io.BytesIO()
    Image.fromarray(np.clip(pixels, 0, 255).astype("uint8")).save(buffer, "PNG")
    return buffer.getvalue()


def main() -> None:
    with zipfile.ZipFile(DATA / "batch_500.zip") as archive:
        rows = {row["file"]: row for row in csv.DictReader(io.TextIOWrapper(archive.open("batch_500.csv"), "utf-8"))}
        chosen = split(archive)[1]
        for folder in ("day_200", "night_200"):
            (DATA / folder).mkdir(exist_ok=True)
        with open(DATA / "day_200.csv", "w", encoding="utf-8", newline="") as table:
            writer = csv.writer(table, lineterminator="\n")
            writer.writerow(["file", "true_label", "true_name"])
            for seed, name in enumerate(chosen):
                photo = archive.read(name)
                (DATA / "day_200" / name).write_bytes(photo)
                (DATA / "night_200" / name).write_bytes(night(photo, seed))
                writer.writerow([name, rows[name]["true_label"], rows[name]["true_name"]])


if __name__ == "__main__":
    main()
