"""Готовый модуль: заложенные ошибки новой версии модели (Т4.Б2.4). Включаются настройкой DEBUG_FAULT, только на
проверочном стенде и только у vision-canary.

    errors    каждый третий снимок – ответ 500
    slow      каждый ответ на 0,3 с дольше
    labels    «налево» и «направо» перепутаны: коды 200, скорость прежняя, а знак неверный
"""

import asyncio
import itertools

from fastapi import HTTPException

from config import settings

SWAP = {"Движение налево": "Движение направо", "Движение направо": "Движение налево"}
turn = itertools.count(1)


async def before() -> None:
    if settings.debug_fault == "errors" and next(turn) % 3 == 0:
        raise HTTPException(status_code=500, detail="заложенная ошибка новой версии")
    if settings.debug_fault == "slow":
        await asyncio.sleep(0.3)


def after(answer: dict) -> dict:
    """Ответ модели, испорченный или прежний."""
    if settings.debug_fault != "labels" or answer["label_name"] not in SWAP:
        return answer
    wrong = SWAP[answer["label_name"]]
    return {**answer, "label_name": wrong, "label": list(answer["probabilities"]).index(wrong)}
