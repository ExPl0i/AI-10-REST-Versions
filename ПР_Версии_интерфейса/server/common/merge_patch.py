"""JSON Merge Patch, RFC 7396: частичное изменение ресурса (Т4.Б3.1, З4).

    merge({"note": "утро", "distance_km": 5}, {"note": None})      ->  {"distance_km": 5}

Три правила: поля нет в изменении – оно остается как было; значение null – поле удаляется; остальное заменяется.
Вложенный объект меняется по тем же правилам, а список заменяется целиком.
"""

MEDIA_TYPE = "application/merge-patch+json"


# ================================================================ З4. Слияние

def merge(target, patch):
    """Возвращает новый документ, target не меняется."""
    if not isinstance(patch, dict):
        return patch
    result = dict(target) if isinstance(target, dict) else {}
    for name, value in patch.items():
        if value is None:
            result.pop(name, None)
        else:
            result[name] = merge(result.get(name), value)
    return result
