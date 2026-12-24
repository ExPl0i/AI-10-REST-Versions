"""Контракт и код: одно ли и то же они обещают (Т4.Б3.2, З2 и З3).

    python tools/contract.py         список расхождений, код возврата 1, если они есть

Контракт написан руками: openapi/v2.yaml. Описание кода FastAPI строит сам: app.openapi(). Сравниваются адреса, методы,
параметры, тела и ответы. Пояснения и примеры не сравниваются: на работу клиента они не влияют.
"""

import pathlib
import sys

import yaml

SERVER = pathlib.Path(__file__).resolve().parents[1]
PATH = SERVER / "openapi/v2.yaml"
METHODS = ("get", "post", "put", "patch", "delete")
MEANING = ("enum", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "minLength", "maxLength", "pattern",
           "format")                                     # что в схеме, кроме типа, видит клиент


def load(path: pathlib.Path = PATH) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


# ================================================================ З2. Ссылки и операции

def resolve(document: dict, node):
    """Подставляет вместо {"$ref": "#/components/schemas/Car"} то, на что указывает ссылка. Внутри тоже могут быть
    ссылки. Сам документ не меняется."""
    if isinstance(node, list):
        return [resolve(document, one) for one in node]
    if not isinstance(node, dict):
        return node
    if "$ref" in node:
        found = document
        for name in node["$ref"].removeprefix("#/").split("/"):
            found = found[name]
        return resolve(document, found)
    return {name: resolve(document, value) for name, value in node.items()}


def operations(document: dict, prefix: str = "") -> dict[tuple[str, str], dict]:
    """{("GET", "/cars/{car_id}"): операция}. Берутся только адреса, которые начинаются с prefix, сам он отрезается.
    Параметры, общие для адреса, добавляются к параметрам каждой операции."""
    found = {}
    for path, item in document["paths"].items():
        if not path.startswith(prefix):
            continue
        item = resolve(document, item)
        for method in METHODS:
            if method in item:
                parameters = item.get("parameters", []) + item[method].get("parameters", [])
                found[method.upper(), path.removeprefix(prefix)] = {**item[method], "parameters": parameters}
    return found


# ================================================================ Готовая часть: одинаковы ли две схемы

def shape(schema: dict) -> dict:
    """Схема без пояснений: тип, ограничения, поля. Две записи «число или null» приводятся к одному виду."""
    if "anyOf" in schema:
        parts = [shape(one) for one in schema["anyOf"]]
        return {**{name: value for part in parts for name, value in part.items()},
                "type": sorted({kind for part in parts for kind in part["type"]})}
    kinds = schema.get("type", "object")
    found = {"type": sorted([kinds] if isinstance(kinds, str) else kinds)}
    found.update({name: schema[name] for name in MEANING if name in schema})
    if "items" in schema:
        found["items"] = shape(schema["items"])
    if "properties" in schema:
        found["properties"] = {name: shape(value) for name, value in schema["properties"].items()}
        found["required"] = sorted(schema.get("required", []))
    return found


def bodies(part: dict | None) -> dict:
    """{"application/json": вид схемы} у тела запроса или ответа."""
    return {kind: shape(content["schema"]) for kind, content in ((part or {}).get("content") or {}).items()}


def parameters(operation: dict) -> dict:
    return {(one["in"], one["name"]): (one.get("required", False), without_null(shape(one["schema"])))
            for one in operation["parameters"]}


def without_null(found: dict) -> dict:
    """Необязательный параметр в адресе либо есть, либо его нет: значения null там не бывает."""
    return {**found, "type": [kind for kind in found["type"] if kind != "null"]}


# ================================================================ З3. Сравнение

def differences(contract: dict, code: dict) -> list[str]:
    """Чем отличаются операции контракта и кода: понятные строки, по одной на расхождение."""
    found = [f"{method} {path}: есть в контракте, нет в коде" for method, path in contract.keys() - code.keys()]
    found += [f"{method} {path}: есть в коде, нет в контракте" for method, path in code.keys() - contract.keys()]
    for method, path in contract.keys() & code.keys():
        where, mine, real = f"{method} {path}", contract[method, path], code[method, path]
        if parameters(mine) != parameters(real):
            found.append(f"{where}: разные параметры")
        if bodies(mine.get("requestBody")) != bodies(real.get("requestBody")):
            found.append(f"{where}: разное тело запроса")
        for status in sorted(mine["responses"].keys() ^ real["responses"].keys()):
            place = "контракте" if status in mine["responses"] else "коде"
            found.append(f"{where}: код {status} описан только в {place}")
        for status in sorted(mine["responses"].keys() & real["responses"].keys()):
            if bodies(mine["responses"][status]) != bodies(real["responses"][status]):
                found.append(f"{where}: разный ответ {status}")
    return sorted(found)


def check() -> list[str]:
    """Расхождения между openapi/v2.yaml и кодом сервисов trips, vision и reports."""
    sys.path.insert(0, str(SERVER))
    from fastapi import FastAPI

    from reports.v2 import router as reports
    from trips.v2 import router as trips
    from vision.v2 import router as vision
    app = FastAPI()
    for router in (trips, vision, reports):
        app.include_router(router)
    return differences(operations(load()), operations(app.openapi(), prefix="/v2"))


if __name__ == "__main__":
    problems = check()
    print("\n".join(problems) or "контракт и код совпадают")
    sys.exit(bool(problems))
