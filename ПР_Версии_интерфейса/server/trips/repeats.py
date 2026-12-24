"""Повышенная сложность Т4.Б3.4: повтор POST с тем же ключом Idempotency-Key не создает вторую запись.

Ключ придумывает клиент. Ответ хранится в Redis сутки. Команда SET с NX ставит ключ, только если его нет: из
одновременных повторов ее выполнит один, остальные увидят, что запрос уже выполняется.
"""

import hashlib
import json

import redis

from common.problems import Problem

BUSY_SECONDS, KEEP_SECONDS = 30, 86_400


def once(store: redis.Redis, key: str | None, body: dict, create) -> tuple[dict, bool]:
    """(ответ create(), повтор ли это). Для одного ключа create выполняется только один раз."""
    if key is None:
        return create(), False
    name = "idempotency:v2:" + key
    mark = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    try:
        ours = store.set(name, json.dumps({"mark": mark}), nx=True, ex=BUSY_SECONDS)
        saved = None if ours else json.loads(store.get(name) or "{}")
    except redis.RedisError:
        raise Problem("service-unavailable", "Хранилище ключей не отвечает", {"Retry-After": "5"}) from None
    if ours:
        try:
            answer = create()
        except Exception:
            store.delete(name)                           # запрос не удался, повторить его можно
            raise
        store.set(name, json.dumps({"mark": mark, "answer": answer}), ex=KEEP_SECONDS)
        return answer, False
    if saved.get("mark", mark) != mark:
        raise Problem("key-reused", "С этим ключом уже приходил другой запрос")
    if "answer" not in saved:
        raise Problem("in-progress", "Запрос с этим ключом еще выполняется", {"Retry-After": "1"})
    return saved["answer"], True
