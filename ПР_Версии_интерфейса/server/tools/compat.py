"""Не сломает ли новый контракт старых клиентов (Т4.Б3.5, З3).

    python tools/compat.py origin/main            контракт из папки против контракта ветки main
    python tools/compat.py --files old.yaml new.yaml

Сравнивает программа oasdiff. Ее уровни: ERR – клиенты сломаются, WARN – могут сломаться, INFO – безопасно.
"""

import argparse
import json
import pathlib
import subprocess
import sys

IMAGE = "tufin/oasdiff:v1.46.0"
CONTRACT = pathlib.Path(__file__).resolve().parents[1] / "openapi/v2.yaml"
LEVELS = {1: "INFO", 2: "WARN", 3: "ERR"}


def run(*command: str, **options) -> str:
    done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", **options)
    if done.returncode:
        raise SystemExit(f"{' '.join(command[:3])}: {done.stderr.strip() or done.stdout.strip()}")
    return done.stdout


def changes(old: pathlib.Path, new: pathlib.Path) -> list[dict]:
    """Все изменения контракта: [{"id": ..., "level": 3, "text": ..., "operation": "GET", "path": ...}].

    Файлы копируются в контейнер, а не подключаются томом: в конвейере Docker не видит папку задания."""
    box = run("docker", "create", IMAGE, "changelog", "/old.yaml", "/new.yaml", "--format", "json").strip()
    try:
        run("docker", "cp", str(old), f"{box}:/old.yaml")
        run("docker", "cp", str(new), f"{box}:/new.yaml")
        return json.loads(run("docker", "start", "--attach", box) or "[]") or []
    finally:
        run("docker", "rm", "--force", box)


# ================================================================ З3

def old_contract(ref: str, folder: pathlib.Path) -> str:
    """Контракт из коммита ref. Рабочая папка при этом не меняется."""
    # TODO З3: git show ref:./openapi/v2.yaml, выполнить в папке folder (cwd=)
    raise NotImplementedError("З3: старого контракта еще нет")



def breaking(found: list[dict]) -> list[str]:
    """Строки "ERR GET /trips/{trip_id}: текст" об изменениях, которые ломают клиентов."""
    # TODO З3: только уровень 3 (ERR)
    raise NotImplementedError("З3: отбора еще нет")



# ================================================================ Готовая часть

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("ref", nargs="?", default="origin/main", help="с каким коммитом сравнить")
    parser.add_argument("--files", nargs=2, type=pathlib.Path, metavar=("OLD", "NEW"), help="сравнить два файла")
    args = parser.parse_args()
    if args.files:
        found = changes(*args.files)
    else:
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            old = pathlib.Path(folder) / "old.yaml"
            old.write_text(old_contract(args.ref, CONTRACT.parents[1]), encoding="utf-8")
            found = changes(old, CONTRACT)
    for one in found:
        print(f"{LEVELS[one['level']]:<4} {one.get('operation', '')} {one.get('path', '')}: {one['text']}")
    broken = breaking(found)
    print(f"изменений: {len(found)}, ломают клиентов: {len(broken)}")
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main())
