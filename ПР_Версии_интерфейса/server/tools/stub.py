"""Сервер-заглушка: отвечает примерами из контракта (Т4.Б3.2, З5).

    python tools/stub.py             http://127.0.0.1:8099/api/v2

Партнер пишет свой клиент с заглушкой, пока настоящего сервера нет. Базы у нее нет: она ничего не запоминает, зато
проверяет тело запроса по схеме. Какой ответ нужен, можно попросить заголовком: Prefer: code=409.
"""

import argparse
import json
import pathlib
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from contract import load, operations
from jsonschema import Draft202012Validator

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from common.problems import CATALOG, MEDIA_TYPE  # noqa: E402

PREFIX = "/api/v2"


# ================================================================ З5. Что ответить

def find(found: dict, path: str) -> dict[str, dict]:
    """Операции по адресу /trips/12: {"GET": операция, "PATCH": ...}. Адреса нет в контракте – пустой словарь."""
    return {method: operation for (method, template), operation in found.items()
            if re.fullmatch(re.sub(r"\{[^}]+\}", "[^/]+", template), path)}


def example(operation: dict, status: str) -> tuple[int, object]:
    """(код, пример тела) этого ответа. Тела у ответа нет – None."""
    content = operation["responses"][status].get("content")
    return int(status), next(iter(content.values()))["example"] if content else None


def trouble(name: str, path: str, detail: str, **extra) -> tuple[int, dict]:
    """Описание проблемы, как у настоящего сервиса (Т4.Б3.4)."""
    status, title, _ = CATALOG[name]
    return status, {"type": f"/api/v2/problems/{name}", "title": title, "status": status, "detail": detail,
                    "instance": f"/api/v2{path}", **extra}


def reply(found: dict, method: str, path: str, body=None, prefer: str | None = None) -> tuple[int, object]:
    """(код, тело): 404 – адреса нет, 405 – нет такого метода, 422 – тело не подходит под схему, иначе пример.
    prefer – код, о котором попросил клиент: если он описан в контракте, отвечаем им."""
    here = find(found, path)
    if not here:
        return trouble("not-found", path, f"Адреса {path} в контракте нет")
    if method not in here:
        return trouble("wrong-method", path, f"У адреса {path} есть {', '.join(sorted(here))}")
    operation = here[method]
    if prefer in operation["responses"]:
        return example(operation, prefer)
    if "requestBody" in operation:
        schema = next(iter(operation["requestBody"]["content"].values()))["schema"]
        problems = [{"field": ".".join(["body", *map(str, error.path)]), "message": error.message}
                    for error in Draft202012Validator(schema).iter_errors(body)]
        if problems:
            return trouble("invalid-request", path, "Тело не подходит под схему", errors=problems)
    return example(operation, min(operation["responses"]))


# ================================================================ Готовая часть: сервер

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    found: dict = {}

    def log_message(self, *args):
        pass

    def answer(self):
        text = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        try:
            body = json.loads(text) if text else None
        except ValueError:
            body = text.decode(errors="replace")
        path = self.path.partition("?")[0].removeprefix(PREFIX)
        prefer = re.search(r"code=(\d{3})", self.headers.get("Prefer", ""))
        status, data = reply(self.found, self.command, path, body, prefer and prefer[1])
        self.send_response(status)
        data = b"" if data is None else json.dumps(data, ensure_ascii=False).encode()
        if status == 201:
            self.send_header("Location", f"{PREFIX}{path}/{json.loads(data)['id']}")
        if data:
            self.send_header("Content-Type", MEDIA_TYPE if status >= 400 else "application/json")
        if status != 204:
            self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = answer


def serve(port: int) -> ThreadingHTTPServer:
    Handler.found = operations(load())
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8099)
    port = parser.parse_args().port
    print(f"заглушка: http://localhost:{port}{PREFIX}/cars, остановить – Ctrl+C")
    try:
        serve(port).serve_forever()
    except KeyboardInterrupt:
        pass
