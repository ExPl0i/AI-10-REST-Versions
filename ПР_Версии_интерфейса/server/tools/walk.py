"""Обход списка по ссылкам (Т4.Б3.3, З6).

    python tools/walk.py "http://127.0.0.1:8090/api/v2/trips?limit=100"

Клиент не знает, что такое курсор. Он читает заголовок Link и переходит по ссылке rel="next", пока она есть.
"""

import json
import re
import sys
import urllib.request
from collections.abc import Iterator
from urllib.parse import urljoin

OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


# ================================================================ З6. Обход

def next_url(url: str, header: str | None) -> str | None:
    """Полный адрес следующей страницы. Ссылка в заголовке относительная: <?limit=50&cursor=...>; rel="next"."""
    for target, rel in re.findall(r'<([^>]*)>; *rel="([^"]+)"', header or ""):
        if rel == "next":
            return urljoin(url, target)
    return None


def walk(url: str | None) -> Iterator[dict]:
    """Все записи списка, страница за страницей."""
    while url:
        with OPENER.open(url, timeout=30) as answer:
            yield from json.load(answer)
            url = next_url(url, answer.headers.get("Link"))


# ================================================================ Готовая часть

if __name__ == "__main__":
    print("записей:", sum(1 for _ in walk(sys.argv[1])))
