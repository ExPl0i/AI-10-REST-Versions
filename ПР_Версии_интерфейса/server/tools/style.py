"""Правила стиля интерфейса (Т4.Б3.2, З2). Каждое правило – функция: контракт -> список мест, где оно нарушено.

    python tools/style.py            проверить openapi/v2.yaml, код возврата 1, если есть нарушения
"""

import re
import sys

from contract import load, operations

VERBS = {"add", "cancel", "classify", "create", "delete", "finish", "get", "list", "make", "remove", "send", "set",
         "start", "stop", "update"}


def segments(path: str) -> list[str]:
    """/trips/{trip_id}/frames -> ["trips", "frames"]: части адреса без параметров."""
    return [one for one in path.strip("/").split("/") if not one.startswith("{")]


# ================================================================ З2. Правила

def plural(contract: dict) -> list[str]:
    """Коллекция называется во множественном числе: за ней в адресе идет номер, и слово кончается на s."""
    return [path for path in contract["paths"]
            for name in re.findall(r"/([^/{}]+)/\{", path) if not name.endswith("s")]


def no_verbs(contract: dict) -> list[str]:
    """В адресе нет действий: ни слова из VERBS."""
    return [path for path in contract["paths"] if VERBS & set(segments(path))]


def client_errors(contract: dict) -> list[str]:
    """Клиент что-то передает (параметры или тело) – значит, может ошибиться: описан хотя бы один ответ 4xx."""
    return [f"{method} {path}" for (method, path), one in operations(contract).items()
            if (one["parameters"] or "requestBody" in one)
            and not any(status.startswith("4") for status in one["responses"])]


def examples(contract: dict) -> list[str]:
    """У тела запроса и у тела каждого успешного ответа есть пример: example или examples."""
    found = []
    for (method, path), one in operations(contract).items():
        parts = [one.get("requestBody", {})] + [part for status, part in one["responses"].items() if status[0] == "2"]
        if any(not content.keys() & {"example", "examples"} for part in parts
               for content in part.get("content", {}).values()):
            found.append(f"{method} {path}")
    return found


def snake_case(contract: dict) -> list[str]:
    """Поля схем пишутся строчными буквами через подчеркивание: started_at, а не startedAt."""
    return [f"{name}.{field}" for name, schema in contract["components"]["schemas"].items()
            for field in schema.get("properties", {}) if not re.fullmatch(r"[a-z][a-z0-9_]*", field)]


# ================================================================ Т4.Б3.4, З2

def problems(contract: dict) -> list[str]:
    """Ответ с ошибкой – описание проблемы: тип application/problem+json и поля type, title, status, detail."""
    need = {"type", "title", "status", "detail"}
    return [f"{method} {path}: {status}" for (method, path), one in operations(contract).items()
            for status, answer in one["responses"].items() if status[0] in "45"
            if set(answer.get("content", {})) != {"application/problem+json"}
            or not need <= set(answer["content"]["application/problem+json"]["schema"].get("required", []))]


# ================================================================ Готовая часть

RULES = {"множественное число": plural, "нет глаголов": no_verbs, "ошибки 4xx": client_errors, "примеры": examples,
         "имена полей": snake_case, "описание проблемы": problems}


def check(contract: dict) -> list[str]:
    return [f"{name}: {place}" for name, rule in RULES.items() for place in rule(contract)]


if __name__ == "__main__":
    found = check(load())
    print("\n".join(found) or "нарушений нет")
    sys.exit(bool(found))
